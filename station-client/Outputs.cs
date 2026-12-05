using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

namespace AipStation
{
    /// <summary>INI 文件的编码方式（现场上位机的读法各不相同，必须可配）。</summary>
    internal enum IniEncodingKind
    {
        Utf8NoBom = 0,
        Utf8Bom = 1,
        Utf16LeBom = 2,
        Gbk = 3
    }

    /// <summary>一个 ROI/区域在 INI 里的两条记录：结果与原始应答。</summary>
    internal class IniRoiEntry
    {
        public string Key = "";
        public string Name = "";
        public string Result = "OK";
        public string Response = "";
    }

    /// <summary>
    /// 写每日 INI（上位机读）+ 滚动 results.ini。
    ///
    /// 格式与旧客户端（NocodeRoi）完全一致，上位机的读法不用改：
    /// <code>
    /// [AI Nocode Test Result VPPASF-10849-CP12345678]
    /// VSN=VPPASF-10849-CP12345678
    /// Result=OK
    /// ROI_1=OK
    /// ROI_1_Response=Classification: OK;0.12000;1.0
    /// </code>
    ///
    /// 三个必须守住的性质：
    /// 1. 同一天内同一个 VSN 重跑 → 替换那一段，不追加重复段；
    /// 2. 文件编码与设置一致，读到别的 BOM 就报错而不是乱写（否则上位机读到乱码）；
    /// 3. results.ini 超过 15 KB 从头丢整段，只保留最近的结果。
    /// </summary>
    internal static class IniResultWriter
    {
        public const string SectionPrefix = "AI Nocode Test Result";
        public const string RollingName = "results.ini";
        public const int RollingMaxBytes = 15 * 1024;
        private const string DefaultTemplate = "{yyyy-MM-dd}.ini";

        private static readonly Regex DateName = new Regex(@"^(\d{4})-(\d{2})-(\d{2})\.ini$", RegexOptions.IgnoreCase);
        private static readonly Regex InvalidChars = new Regex("[<>:\"/\\\\|?*\\x00-\\x1f]");

        public static string ParseEncoding(string text)
        {
            if (string.IsNullOrEmpty(text)) return "Utf8NoBom";
            string t = text.Trim();
            if (string.Equals(t, "Utf8Bom", StringComparison.OrdinalIgnoreCase)) return "Utf8Bom";
            if (string.Equals(t, "Utf16LEBom", StringComparison.OrdinalIgnoreCase)) return "Utf16LEBom";
            if (string.Equals(t, "Gbk", StringComparison.OrdinalIgnoreCase)) return "Gbk";
            return "Utf8NoBom";
        }

        private static IniEncodingKind KindOf(string name)
        {
            switch (ParseEncoding(name))
            {
                case "Utf8Bom": return IniEncodingKind.Utf8Bom;
                case "Utf16LEBom": return IniEncodingKind.Utf16LeBom;
                case "Gbk": return IniEncodingKind.Gbk;
                default: return IniEncodingKind.Utf8NoBom;
            }
        }

        private static Encoding TextEncoding(IniEncodingKind kind)
        {
            if (kind == IniEncodingKind.Gbk) return Encoding.GetEncoding(936);
            if (kind == IniEncodingKind.Utf16LeBom) return new UnicodeEncoding(false, false);
            return new UTF8Encoding(false);
        }

        private static byte[] Encode(string text, IniEncodingKind kind, bool includeBom)
        {
            byte[] body = TextEncoding(kind).GetBytes(text);
            if (!includeBom) return body;
            byte[] prefix;
            if (kind == IniEncodingKind.Utf8Bom) prefix = new byte[] { 0xEF, 0xBB, 0xBF };
            else if (kind == IniEncodingKind.Utf16LeBom) prefix = new byte[] { 0xFF, 0xFE };
            else return body;
            byte[] all = new byte[prefix.Length + body.Length];
            Buffer.BlockCopy(prefix, 0, all, 0, prefix.Length);
            Buffer.BlockCopy(body, 0, all, prefix.Length, body.Length);
            return all;
        }

        /// <summary>读文件并按配置校验编码；编码不符返回 null 并给出原因。</summary>
        private static string ReadChecked(string path, IniEncodingKind kind, out string error)
        {
            error = null;
            if (!File.Exists(path)) return "";
            byte[] data = File.ReadAllBytes(path);
            if (data.Length == 0) return "";
            if (data.Length >= 3 && data[0] == 0xEF && data[1] == 0xBB && data[2] == 0xBF)
            {
                if (kind != IniEncodingKind.Utf8NoBom && kind != IniEncodingKind.Utf8Bom)
                {
                    error = "INI 编码与设置不一致（文件是 UTF-8，设置是 " + kind + "）：" + Path.GetFileName(path);
                    return null;
                }
                return new UTF8Encoding(false).GetString(data, 3, data.Length - 3);
            }
            if (data.Length >= 2 && data[0] == 0xFF && data[1] == 0xFE)
            {
                if (kind != IniEncodingKind.Utf16LeBom)
                {
                    error = "INI 编码与设置不一致（文件是 UTF-16LE，设置是 " + kind + "）：" + Path.GetFileName(path);
                    return null;
                }
                return new UnicodeEncoding(false, false).GetString(data, 2, data.Length - 2);
            }
            if (kind == IniEncodingKind.Utf16LeBom)
            {
                error = "INI 文件缺少 UTF-16LE BOM，与设置不一致：" + Path.GetFileName(path);
                return null;
            }
            if (kind == IniEncodingKind.Gbk)
            {
                return Encoding.GetEncoding(936).GetString(data);
            }
            return new UTF8Encoding(false).GetString(data);
        }

        /// <summary>把一行里的换行压平，避免 INI 记录跨行（值里的换行写 \n）。</summary>
        private static string OneLine(string text)
        {
            if (text == null) return "";
            return text.Replace("\r\n", "\\n").Replace("\r", "\\n").Replace("\n", "\\n").Trim();
        }

        private static string SafeName(string name)
        {
            string cleaned = InvalidChars.Replace(name ?? "", "_").Trim().TrimEnd('.', ' ');
            return string.IsNullOrEmpty(cleaned) ? "image" : cleaned;
        }

        /// <summary>渲染文件名模板（{yyyy-MM-dd} {yyyy} {MM} {dd} {image} {vsn} {profile}）。</summary>
        public static string RenderFileName(string template, string imageStem, DateTime now)
        {
            string value = string.IsNullOrEmpty(template) ? DefaultTemplate : template;
            string stem = SafeName(imageStem);
            value = value.Replace("{vsn}", stem).Replace("{image}", stem).Replace("{profile}", "station");
            value = value.Replace("{yyyy-MM-dd}", now.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture));
            value = value.Replace("{yyyy-MM}", now.ToString("yyyy-MM", CultureInfo.InvariantCulture));
            value = value.Replace("{yyyy}", now.ToString("yyyy", CultureInfo.InvariantCulture));
            value = value.Replace("{MM}", now.ToString("MM", CultureInfo.InvariantCulture));
            value = value.Replace("{dd}", now.ToString("dd", CultureInfo.InvariantCulture));
            value = SafeName(value);
            if (Path.GetExtension(value).Length == 0) value += ".ini";
            return value;
        }

        private static string BuildRecord(string vsn, string overall, IList<IniRoiEntry> rois)
        {
            string section = SafeName(OneLine(vsn)).Replace("[", "_").Replace("]", "_");
            if (section.Length == 0) section = "UNKNOWN";
            var sb = new StringBuilder();
            sb.Append("[").Append(SectionPrefix).Append(" ").Append(section).Append("]\r\n");
            sb.Append("VSN=").Append(OneLine(vsn)).Append("\r\n");
            sb.Append("Result=").Append(overall == "OK" ? "OK" : "NG").Append("\r\n");
            for (int i = 0; i < rois.Count; i++)
            {
                IniRoiEntry roi = rois[i];
                int number = i + 1;
                sb.Append("ROI_").Append(number).Append("=").Append(roi.Result == "OK" ? "OK" : "NG").Append("\r\n");
                string response = OneLine(roi.Response);
                if (response.Length == 0) response = "ERROR: EmptyResponse";
                sb.Append("ROI_").Append(number).Append("_Response=").Append(response).Append("\r\n");
            }
            return sb.ToString();
        }

        /// <summary>把文本按 [段] 切开，返回 (header, blockText) 列表；首段无 header 时 header 为空串。</summary>
        private static List<KeyValuePair<string, string>> SplitSections(string text)
        {
            var list = new List<KeyValuePair<string, string>>();
            if (string.IsNullOrEmpty(text)) return list;
            string[] lines = text.Replace("\r\n", "\n").Split('\n');
            string header = null;
            var body = new StringBuilder();
            foreach (string line in lines)
            {
                string trimmed = line.Trim();
                if (trimmed.StartsWith("[") && trimmed.EndsWith("]"))
                {
                    if (header != null) list.Add(new KeyValuePair<string, string>(header, body.ToString()));
                    header = trimmed;
                    body.Length = 0;
                    body.Append(line).Append("\n");
                }
                else if (header != null)
                {
                    body.Append(line).Append("\n");
                }
            }
            if (header != null) list.Add(new KeyValuePair<string, string>(header, body.ToString()));
            return list;
        }

        /// <summary>同 VSN 替换该段，其他段保持原顺序；段之间空一行（与旧客户端产物一致）。</summary>
        private static string MergeSection(string existing, string sectionHeader, string record)
        {
            List<KeyValuePair<string, string>> blocks = SplitSections(existing);
            var parts = new List<string>();
            bool replaced = false;
            foreach (KeyValuePair<string, string> block in blocks)
            {
                if (string.Equals(block.Key, sectionHeader, StringComparison.OrdinalIgnoreCase))
                {
                    if (replaced) continue; // 历史遗留的重复段直接合并掉
                    parts.Add(record.TrimEnd('\r', '\n'));
                    replaced = true;
                }
                else
                {
                    parts.Add(block.Value.TrimEnd('\r', '\n'));
                }
            }
            if (!replaced) parts.Add(record.TrimEnd('\r', '\n'));
            return string.Join("\r\n\r\n", parts.ToArray()) + "\r\n";
        }

        private static void WriteAllBytesAtomic(string path, byte[] data)
        {
            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            string temp = path + ".tmp";
            File.WriteAllBytes(temp, data);
            if (File.Exists(path)) File.Delete(path);
            File.Move(temp, path);
        }

        /// <summary>
        /// 写一条结果。返回写出的日文件路径；未配置目录或失败时返回 null，并在 <paramref name="error"/> 里给原因。
        /// </summary>
        public static string Write(
            string directory,
            string template,
            string encodingName,
            int retentionDays,
            string vsn,
            string overall,
            IList<IniRoiEntry> rois,
            DateTime now,
            out string error)
        {
            error = null;
            if (string.IsNullOrEmpty(directory) || directory.Trim().Length == 0) return null;
            IniEncodingKind kind = KindOf(encodingName);
            string dir = directory;
            try
            {
                Directory.CreateDirectory(dir);
            }
            catch (Exception ex)
            {
                error = "INI 目录不可用：" + ex.Message;
                return null;
            }

            string path = Path.Combine(dir, RenderFileName(template, vsn, now));
            string record = BuildRecord(vsn, overall, rois);
            string header = "[" + SectionPrefix + " " + SafeName(OneLine(vsn)).Replace("[", "_").Replace("]", "_") + "]";

            try
            {
                string existing = ReadChecked(path, kind, out error);
                if (existing == null) return null;
                string merged = MergeSection(existing, header, record);
                WriteAllBytesAtomic(path, Encode(merged, kind, kind == IniEncodingKind.Utf8Bom || kind == IniEncodingKind.Utf16LeBom));
            }
            catch (Exception ex)
            {
                error = "INI 写入失败：" + ex.Message;
                return null;
            }

            // 滚动文件：给只读"最新一条"的读取方
            try
            {
                string rolling = Path.Combine(dir, RollingName);
                if (!string.Equals(Path.GetFileName(path), RollingName, StringComparison.OrdinalIgnoreCase))
                {
                    string text = ReadChecked(rolling, kind, out error);
                    if (text == null) return path;
                    text = MergeSection(text, header, record);
                    while (Encode(text, kind, false).Length > RollingMaxBytes)
                    {
                        List<KeyValuePair<string, string>> blocks = SplitSections(text);
                        if (blocks.Count <= 1) break;
                        var kept = new List<string>();
                        for (int i = 1; i < blocks.Count; i++) kept.Add(blocks[i].Value.TrimEnd('\r', '\n'));
                        text = string.Join("\r\n\r\n", kept.ToArray()) + "\r\n";
                    }
                    WriteAllBytesAtomic(rolling, Encode(text, kind, kind == IniEncodingKind.Utf8Bom || kind == IniEncodingKind.Utf16LeBom));
                }
            }
            catch (Exception ex)
            {
                error = "results.ini 写入失败（日文件已写）：" + ex.Message;
            }

            try
            {
                PruneDaily(dir, retentionDays, now);
            }
            catch (Exception ex)
            {
                if (error == null) error = "INI 清理失败：" + ex.Message;
            }
            return path;
        }

        /// <summary>按文件名里的日期清理日文件；results.ini、非日期文件、子目录一律不动。</summary>
        public static int PruneDaily(string directory, int retentionDays, DateTime now)
        {
            if (retentionDays <= 0 || string.IsNullOrEmpty(directory) || !Directory.Exists(directory)) return 0;
            DateTime today = now.Date;
            DateTime keepFrom = today.AddDays(-(retentionDays - 1));
            int deleted = 0;
            foreach (string path in Directory.GetFiles(directory, "*.ini"))
            {
                string name = Path.GetFileName(path);
                if (string.Equals(name, RollingName, StringComparison.OrdinalIgnoreCase)) continue;
                Match m = DateName.Match(name);
                if (!m.Success) continue;
                DateTime date;
                string text = m.Groups[1].Value + "-" + m.Groups[2].Value + "-" + m.Groups[3].Value;
                if (!DateTime.TryParseExact(text, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out date)) continue;
                if (date >= keepFrom) continue;
                try
                {
                    File.Delete(path);
                    deleted++;
                }
                catch
                {
                    // 被占用就下次再删，不抛
                }
            }
            return deleted;
        }
    }
}
