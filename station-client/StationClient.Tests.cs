using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace AipStation.Tests
{
    /// <summary>
    /// 客户端落盘逻辑自检。没有 NUnit/xUnit（.NET Framework 4.8 单文件编译），
    /// 就用一个控制台入口跑断言：build-tests.ps1 编译并执行，返回非 0 表示失败。
    ///
    /// 覆盖两条最容易出错、且出错会直接影响产线的路径：
    /// - INI：同件号覆盖、编码/BOM、滚动截断、按日清理
    /// - 等图：稳定判定、文件消失、超时
    /// </summary>
    internal static class Program
    {
        private static int _passed;
        private static readonly List<string> Failures = new List<string>();

        private static void Check(bool condition, string message)
        {
            if (condition)
            {
                _passed++;
                Console.WriteLine("  ok   " + message);
            }
            else
            {
                Failures.Add(message);
                Console.WriteLine("  FAIL " + message);
            }
        }

        private static void CheckEqual(string expected, string actual, string message)
        {
            Check(string.Equals(expected, actual, StringComparison.Ordinal),
                message + "（期望 " + Show(expected) + "，实际 " + Show(actual) + "）");
        }

        private static string Show(string text)
        {
            if (text == null) return "<null>";
            string one = text.Replace("\r", "\\r").Replace("\n", "\\n");
            return one.Length > 60 ? one.Substring(0, 60) + "…" : one;
        }

        private static string TempDir(string name)
        {
            string dir = Path.Combine(Path.GetTempPath(), "aip-ctest-" + name + "-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            return dir;
        }

        private static string ReadText(string path, string encoding)
        {
            byte[] data = File.ReadAllBytes(path);
            int skip = 0;
            if (data.Length >= 3 && data[0] == 0xEF && data[1] == 0xBB && data[2] == 0xBF) skip = 3;
            else if (data.Length >= 2 && data[0] == 0xFF && data[1] == 0xFE) skip = 2;
            Encoding enc = string.Equals(encoding, "Utf16LEBom", StringComparison.OrdinalIgnoreCase)
                ? new UnicodeEncoding(false, false)
                : string.Equals(encoding, "Gbk", StringComparison.OrdinalIgnoreCase)
                    ? Encoding.GetEncoding(936)
                    : new UTF8Encoding(false);
            return enc.GetString(data, skip, data.Length - skip);
        }

        private static List<IniRoiEntry> Rois(params string[] results)
        {
            var list = new List<IniRoiEntry>();
            for (int i = 0; i < results.Length; i++)
            {
                list.Add(new IniRoiEntry
                {
                    Key = "r" + (i + 1),
                    Name = "区域" + (i + 1),
                    Result = results[i],
                    Response = results[i] == "OK" ? "Classification: OK;0.12000;1.0" : "Classification: NG;0.81000;0.0"
                });
            }
            return list;
        }

        private static void TestIniBasics()
        {
            Console.WriteLine("[INI 基本写入]");
            string dir = TempDir("basic");
            DateTime now = new DateTime(2026, 12, 6, 9, 30, 0);
            string error;

            string path = IniResultWriter.Write(dir, "{yyyy-MM-dd}.ini", "Utf8NoBom", 7,
                "VPPASF-10849-CP12345678", "OK", Rois("OK", "OK"), now, out error);
            Check(error == null, "写入无错误");
            Check(path != null && File.Exists(path), "日文件已生成");
            CheckEqual("2026-12-06.ini", Path.GetFileName(path), "文件名按 yyyy-MM-dd");

            string text = ReadText(path, "Utf8NoBom");
            Check(text.Contains("[AI Nocode Test Result VPPASF-10849-CP12345678]"), "段落头正确");
            Check(text.Contains("VSN=VPPASF-10849-CP12345678"), "VSN 正确");
            Check(text.Contains("Result=OK"), "整件结果 OK");
            Check(text.Contains("ROI_1=OK") && text.Contains("ROI_2=OK"), "逐区域两行");
            Check(text.Contains("ROI_2_Response=Classification: OK;0.12000;1.0"), "应答原样写入");
            Check(File.Exists(Path.Combine(dir, "results.ini")), "同时生成 results.ini");
            Directory.Delete(dir, true);
        }

        private static void TestSameVsnOverwrites()
        {
            Console.WriteLine("[INI 同件号覆盖]");
            string dir = TempDir("overwrite");
            DateTime now = new DateTime(2026, 12, 6, 10, 0, 0);
            string error;
            IniResultWriter.Write(dir, "{yyyy-MM-dd}.ini", "Utf8NoBom", 7, "A-1", "OK", Rois("OK"), now, out error);
            IniResultWriter.Write(dir, "{yyyy-MM-dd}.ini", "Utf8NoBom", 7, "B-1", "OK", Rois("OK"), now, out error);
            IniResultWriter.Write(dir, "{yyyy-MM-dd}.ini", "Utf8NoBom", 7, "A-1", "NG", Rois("NG", "OK"), now, out error);

            string text = ReadText(Path.Combine(dir, "2026-12-06.ini"), "Utf8NoBom");
            int aCount = CountOf(text, "[AI Nocode Test Result A-1]");
            Check(aCount == 1, "同件号只保留一段（实际 " + aCount + " 段）");
            Check(text.Contains("[AI Nocode Test Result B-1]"), "另一件号仍在");
            Check(!text.Contains("[AI Nocode Test Result A-1]\r\nVSN=A-1\r\nResult=OK"), "旧结论被替换");
            Check(text.Contains("ROI_2=OK"), "第二次的第二个区域写入");
            Directory.Delete(dir, true);
        }

        private static int CountOf(string text, string needle)
        {
            int count = 0;
            int index = 0;
            while ((index = text.IndexOf(needle, index, StringComparison.Ordinal)) >= 0)
            {
                count++;
                index += needle.Length;
            }
            return count;
        }

        private static void TestEncodings()
        {
            Console.WriteLine("[INI 编码]");
            DateTime now = new DateTime(2026, 12, 6, 11, 0, 0);
            foreach (string encoding in new string[] { "Utf8NoBom", "Utf8Bom", "Utf16LEBom", "Gbk" })
            {
                string dir = TempDir("enc-" + encoding);
                string error;
                string path = IniResultWriter.Write(dir, "{yyyy-MM-dd}.ini", encoding, 7,
                    "中文件号-A1", "OK", Rois("OK"), now, out error);
                Check(error == null, encoding + "：写入无错误");
                byte[] data = File.ReadAllBytes(path);
                bool bom8 = data.Length >= 3 && data[0] == 0xEF && data[1] == 0xBB && data[2] == 0xBF;
                bool bom16 = data.Length >= 2 && data[0] == 0xFF && data[1] == 0xFE;
                if (encoding == "Utf8NoBom") Check(!bom8 && !bom16, "Utf8NoBom：无 BOM");
                if (encoding == "Utf8Bom") Check(bom8, "Utf8Bom：有 UTF-8 BOM");
                if (encoding == "Utf16LEBom") Check(bom16, "Utf16LEBom：有 UTF-16LE BOM");
                if (encoding == "Gbk") Check(!bom8 && !bom16, "Gbk：无 BOM");
                Check(ReadText(path, encoding).Contains("中文件号-A1"), encoding + "：中文可读回");
                Directory.Delete(dir, true);
            }

            // 编码不符必须报错，而不是把文件写坏
            string mixed = TempDir("enc-mixed");
            string err;
            IniResultWriter.Write(mixed, "{yyyy-MM-dd}.ini", "Utf16LEBom", 7, "A-1", "OK", Rois("OK"), now, out err);
            IniResultWriter.Write(mixed, "{yyyy-MM-dd}.ini", "Utf8NoBom", 7, "A-1", "OK", Rois("OK"), now, out err);
            Check(err != null && err.Contains("不一致"), "UTF-16 文件配 UTF-8 设置时报错");
            Directory.Delete(mixed, true);
        }

        private static void TestRollingCap()
        {
            Console.WriteLine("[results.ini 15KB 滚动]");
            string dir = TempDir("rolling");
            DateTime now = new DateTime(2026, 12, 6, 12, 0, 0);
            string error;
            for (int i = 0; i < 120; i++)
            {
                IniResultWriter.Write(dir, "{yyyy-MM-dd}.ini", "Utf8NoBom", 7,
                    "P-" + i.ToString("D4"), "NG", Rois("NG", "NG", "OK"), now, out error);
            }
            string rolling = Path.Combine(dir, "results.ini");
            long size = new FileInfo(rolling).Length;
            Check(size <= IniResultWriter.RollingMaxBytes, "滚动文件不超 15KB（实际 " + size + " 字节）");
            string text = ReadText(rolling, "Utf8NoBom");
            Check(text.Contains("[AI Nocode Test Result P-0119]"), "保留最新一条");
            Check(!text.Contains("[AI Nocode Test Result P-0000]"), "最旧的段被丢弃");
            long daily = new FileInfo(Path.Combine(dir, "2026-12-06.ini")).Length;
            Check(daily > 0, "日文件不受滚动影响");
            Directory.Delete(dir, true);
        }

        private static void TestRetention()
        {
            Console.WriteLine("[INI 按日清理]");
            string dir = TempDir("retention");
            File.WriteAllText(Path.Combine(dir, "2026-01-01.ini"), "[old]");
            File.WriteAllText(Path.Combine(dir, "2026-12-04.ini"), "[yesterday]");
            File.WriteAllText(Path.Combine(dir, "2026-12-05.ini"), "[today]");
            File.WriteAllText(Path.Combine(dir, "results.ini"), "[rolling]");
            File.WriteAllText(Path.Combine(dir, "notes.txt"), "keep me");
            File.WriteAllText(Path.Combine(dir, "backup-2026-01-01.ini"), "[not a daily name]");

            int deleted = IniResultWriter.PruneDaily(dir, 2, new DateTime(2026, 12, 5, 8, 0, 0));
            Check(deleted == 1, "只删过期的一条（实际 " + deleted + "）");
            Check(!File.Exists(Path.Combine(dir, "2026-01-01.ini")), "过期日文件已删");
            Check(File.Exists(Path.Combine(dir, "2026-12-04.ini")), "保留期内保留");
            Check(File.Exists(Path.Combine(dir, "results.ini")), "results.ini 不动");
            Check(File.Exists(Path.Combine(dir, "notes.txt")), "非 INI 不动");
            Check(File.Exists(Path.Combine(dir, "backup-2026-01-01.ini")), "名字不规则的不动");
            Directory.Delete(dir, true);
        }

        private static void TestFileReady()
        {
            Console.WriteLine("[等图]");
            string dir = TempDir("ready");

            string stable = Path.Combine(dir, "stable.png");
            File.WriteAllBytes(stable, new byte[1024]);
            Stopwatch sw = Stopwatch.StartNew();
            FileReadyState state = FileReady.WaitAsync(stable, 5000).Result;
            sw.Stop();
            Check(state == FileReadyState.Ready, "写完的文件直接 Ready");
            Check(sw.ElapsedMilliseconds < 1000, "已稳定的文件不用干等（" + sw.ElapsedMilliseconds + "ms）");

            string missing = Path.Combine(dir, "gone.png");
            Check(FileReady.WaitAsync(missing, 3000).Result == FileReadyState.Vanished, "不存在的文件 → Vanished");

            // 边写边等：写入 600ms，应等它写完再 Ready
            string growing = Path.Combine(dir, "growing.png");
            var writer = Task.Run(() =>
            {
                using (var fs = new FileStream(growing, FileMode.Create, FileAccess.Write, FileShare.ReadWrite))
                {
                    for (int i = 0; i < 6; i++)
                    {
                        byte[] chunk = new byte[256];
                        fs.Write(chunk, 0, chunk.Length);
                        fs.Flush();
                        Thread.Sleep(100);
                    }
                }
            });
            Stopwatch grow = Stopwatch.StartNew();
            FileReadyState grew = FileReady.WaitAsync(growing, 10000).Result;
            grow.Stop();
            writer.Wait();
            Check(grew == FileReadyState.Ready, "持续写入的文件最终 Ready");
            Check(grow.ElapsedMilliseconds >= 400, "确实等到了写完（" + grow.ElapsedMilliseconds + "ms）");
            Check(new FileInfo(growing).Length == 1536, "读到的是完整长度");

            // 一直写不停 → 超时
            string busy = Path.Combine(dir, "busy.png");
            var stop = new ManualResetEventSlim(false);
            var busyWriter = Task.Run(() =>
            {
                using (var fs = new FileStream(busy, FileMode.Create, FileAccess.Write, FileShare.ReadWrite))
                {
                    while (!stop.IsSet)
                    {
                        fs.Write(new byte[64], 0, 64);
                        fs.Flush();
                        Thread.Sleep(30);
                    }
                }
            });
            Thread.Sleep(80);
            FileReadyState timedOut = FileReady.WaitAsync(busy, 400).Result;
            stop.Set();
            busyWriter.Wait();
            Check(timedOut == FileReadyState.TimedOut, "一直写不完 → TimedOut");

            Directory.Delete(dir, true);
        }

        private static void TestExactFile()
        {
            Console.WriteLine("[INI 逐字节]");
            string dir = TempDir("exact");
            DateTime now = new DateTime(2026, 12, 6, 9, 0, 0);
            string error;
            IniResultWriter.Write(dir, "{yyyy-MM-dd}.ini", "Utf8NoBom", 7, "A-1", "NG", Rois("OK", "NG"), now, out error);
            string expected =
                "[AI Nocode Test Result A-1]\r\n" +
                "VSN=A-1\r\n" +
                "Result=NG\r\n" +
                "ROI_1=OK\r\n" +
                "ROI_1_Response=Classification: OK;0.12000;1.0\r\n" +
                "ROI_2=NG\r\n" +
                "ROI_2_Response=Classification: NG;0.81000;0.0\r\n";
            CheckEqual(expected, ReadText(Path.Combine(dir, "2026-12-06.ini"), "Utf8NoBom"), "日文件内容与旧客户端格式一致");

            IniResultWriter.Write(dir, "{yyyy-MM-dd}.ini", "Utf8NoBom", 7, "B-1", "OK", Rois("OK"), now, out error);
            string text = ReadText(Path.Combine(dir, "2026-12-06.ini"), "Utf8NoBom");
            Check(text.Contains("0.0\r\n\r\n[AI Nocode Test Result B-1]"), "段之间空一行");
            Directory.Delete(dir, true);
        }

        private static void TestResponseFormat()
        {
            Console.WriteLine("[应答格式与旧客户端一致]");
            // 上层拼的是 Classification: OK;0.12000;1.0；这里只验证字符串格式能被按 ';' 切开三段
            string ok = "Classification: OK;0.12000;1.0";
            string ng = "Classification: NG;0.81000;0.0";
            Check(ok.Split(';').Length == 3, "OK 应答三段");
            Check(ng.Split(';').Length == 3, "NG 应答三段");
            Check(ok.Split(';')[2] == "1.0" && ng.Split(';')[2] == "0.0", "第三段是判定（1.0/0.0）");
        }

        public static int Main()
        {
            Console.OutputEncoding = Encoding.UTF8;
            TestIniBasics();
            TestSameVsnOverwrites();
            TestEncodings();
            TestRollingCap();
            TestRetention();
            TestFileReady();
            TestExactFile();
            TestResponseFormat();

            Console.WriteLine();
            if (Failures.Count == 0)
            {
                Console.WriteLine("PASS " + _passed + " checks");
                return 0;
            }
            Console.WriteLine("FAIL " + Failures.Count + " / " + (_passed + Failures.Count));
            foreach (string failure in Failures) Console.WriteLine(" - " + failure);
            return 1;
        }
    }
}
