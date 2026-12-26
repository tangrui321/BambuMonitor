using System;
using System.IO;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Diagnostics;

namespace BambuMonitorLauncher {
  internal static class Program {
    private static readonly byte[] MAGIC = Encoding.ASCII.GetBytes("BAMBU_EMB1" + new string('\0', 6));
    private const int FOOTER = 64;

    private static int Main(string[] args) {
      try {
        string self = System.Reflection.Assembly.GetExecutingAssembly().Location;
        long length = new FileInfo(self).Length;
        if (length < FOOTER + 1024) return Fail("launcher payload missing");
        byte[] footer = new byte[FOOTER];
        using (FileStream fs = File.OpenRead(self)) {
          fs.Seek(-FOOTER, SeekOrigin.End);
          int got = 0;
          while (got < FOOTER) { int n = fs.Read(footer, got, FOOTER - got); if (n <= 0) break; got += n; }
          if (got != FOOTER) return Fail("cannot read footer");
          for (int i = 0; i < MAGIC.Length; i++) if (footer[i] != MAGIC[i]) return Fail("bad footer magic");
          long offset = BitConverter.ToInt64(footer, 16);
          long payloadLen = BitConverter.ToInt64(footer, 24);
          if (offset < 0 || payloadLen < 0 || offset + payloadLen + FOOTER != length) return Fail("bad footer offsets");
          byte[] payload = new byte[(int)payloadLen];
          fs.Seek(offset, SeekOrigin.Begin);
          int off = 0;
          while (off < payload.Length) { int n = fs.Read(payload, off, payload.Length - off); if (n <= 0) return Fail("short payload"); off += n; }
          string hash;
          using (SHA256 sha = SHA256.Create()) {
            byte[] digest = sha.ComputeHash(payload);
            StringBuilder sb = new StringBuilder(digest.Length * 2);
            foreach (byte b in digest) sb.Append(b.ToString("x2"));
            hash = sb.ToString();
          }
          string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
          if (string.IsNullOrEmpty(local)) local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
          string profile = "clean";
          using (MemoryStream ms = new MemoryStream(payload))
          using (ZipArchive zip = new ZipArchive(ms, ZipArchiveMode.Read)) {
            if (zip.GetEntry("config.json") != null) profile = "configured";
            string dataDir = Path.Combine(local, "BambuDeckMonitor", profile);
            string cacheDir = Path.Combine(dataDir, "runtime", hash);
            string appExe = Path.Combine(cacheDir, "BambuMonitorApp.exe");
            string ready = Path.Combine(cacheDir, ".ready");
            Directory.CreateDirectory(dataDir);
            if (!File.Exists(ready) || !File.Exists(appExe)) {
              if (Directory.Exists(cacheDir)) Directory.Delete(cacheDir, true);
              Directory.CreateDirectory(cacheDir);
              string full = Path.GetFullPath(cacheDir).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
              foreach (ZipArchiveEntry entry in zip.Entries) {
                if (entry.FullName.EndsWith("/")) continue;
                string target = Path.GetFullPath(Path.Combine(cacheDir, entry.FullName.Replace('/', Path.DirectorySeparatorChar)));
                if (!target.StartsWith(full, StringComparison.OrdinalIgnoreCase)) return Fail("unsafe zip entry");
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                using (Stream src = entry.Open())
                using (FileStream dst = File.Create(target)) src.CopyTo(dst);
              }
              File.WriteAllText(ready, "bambu-cached-onedir-v1\n");
            }
            if (profile == "configured") {
              ZipArchiveEntry cfg = zip.GetEntry("config.json");
              string cfgPath = Path.Combine(dataDir, "config.json");
              if (cfg != null && !File.Exists(cfgPath)) {
                using (Stream src = cfg.Open())
                using (FileStream dst = File.Create(cfgPath)) src.CopyTo(dst);
              }
            }
            Environment.SetEnvironmentVariable("BAMBU_DATA_DIR", dataDir);
            Environment.SetEnvironmentVariable("BAMBU_PROFILE", profile);
            Environment.SetEnvironmentVariable("BAMBU_DISABLE_FFMPEG", "1");
            Environment.SetEnvironmentVariable("BAMBU_SINGLE_FILE", "1");
            Environment.SetEnvironmentVariable("BAMBU_BROWSER_PROFILE", Path.Combine(dataDir, "browser-profile"));
            ProcessStartInfo psi = new ProcessStartInfo(appExe);
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.WorkingDirectory = cacheDir;
            StringBuilder sbArgs = new StringBuilder();
            foreach (string a in args) { if (sbArgs.Length > 0) sbArgs.Append(' '); sbArgs.Append('"').Append(a.Replace("\"", "\\\"")).Append('"'); }
            psi.Arguments = sbArgs.ToString();
            Process.Start(psi);
            return 0;
          }
        }
      } catch (Exception ex) {
        return Fail(ex.ToString());
      }
    }

    private static int Fail(string msg) {
      try {
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string dir = Path.Combine(local, "BambuDeckMonitor");
        Directory.CreateDirectory(dir);
        File.AppendAllText(Path.Combine(dir, "launcher-error.log"), DateTime.Now.ToString("s") + " " + msg + "\n");
      } catch {}
      return 1;
    }
  }
}
