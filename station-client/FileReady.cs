using System;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;

namespace AipStation
{
    internal enum FileReadyState
    {
        Ready = 0,
        TimedOut = 1,
        Vanished = 2
    }

    /// <summary>
    /// 等图片"写完"再判定。
    ///
    /// 相机/扫描枪通常是先建文件再往里写，文件一出现就能打开，但可能只有几十 KB，
    /// 这时解码会失败或读到半张图。所以判据是：
    ///   1) 大小非 0；
    ///   2) 大小与修改时间连续 150ms 没有变化。
    ///
    /// 还要区分三种结局：
    ///   - Ready    ：可以处理；
    ///   - TimedOut ：等够了还没稳定，交给调用方记一条"取图失败"（否则上位机会一直等结果）；
    ///   - Vanished ：文件被清理工具删了/改名前就被删了 —— 直接跳过，不写任何结果，
    ///                否则会凭空产生一条错误记录。
    /// </summary>
    internal static class FileReady
    {
        public const int StableMs = 150;
        public const int PollMs = 50;
        /// <summary>连续这么久看不到文件才判"被删"，容忍改名前后的瞬时 ENOENT。</summary>
        public const int VanishedAfterMs = 300;

        public static async Task<FileReadyState> WaitAsync(string path, int timeoutMs)
        {
            Stopwatch clock = Stopwatch.StartNew();
            long lastSize = -1;
            DateTime lastWrite = DateTime.MinValue;
            long stableSince = -1;
            long missingSince = -1;

            while (true)
            {
                long now = clock.ElapsedMilliseconds;
                bool exists;
                long size = -1;
                DateTime write = DateTime.MinValue;
                try
                {
                    FileInfo info = new FileInfo(path);
                    exists = info.Exists;
                    if (exists)
                    {
                        size = info.Length;
                        write = info.LastWriteTimeUtc;
                    }
                }
                catch (IOException)
                {
                    exists = true; // 被独占打开：当作"还没写完"，继续等
                }
                catch (UnauthorizedAccessException)
                {
                    exists = true;
                }

                if (!exists)
                {
                    if (missingSince < 0) missingSince = now;
                    if (now - missingSince >= VanishedAfterMs) return FileReadyState.Vanished;
                }
                else
                {
                    missingSince = -1;
                    if (size <= 0)
                    {
                        stableSince = -1;
                    }
                    else if (size == lastSize && write == lastWrite)
                    {
                        if (stableSince < 0) stableSince = now;
                        else if (now - stableSince >= StableMs) return FileReadyState.Ready;
                    }
                    else
                    {
                        stableSince = now;
                    }
                }
                lastSize = size;
                lastWrite = write;

                if (timeoutMs > 0 && now >= timeoutMs) return FileReadyState.TimedOut;
                await Task.Delay(PollMs);
            }
        }
    }
}
