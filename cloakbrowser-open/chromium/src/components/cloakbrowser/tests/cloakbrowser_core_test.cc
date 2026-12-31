// Copyright 2026 CloakBrowser Open Contributors
// SPDX-License-Identifier: MIT

#include "../fingerprint_config.h"
#include "../persona_tables.h"
#include "../prng.h"
#include "../switches.h"

#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

namespace {

int g_failures = 0;

void Check(bool cond, const char* expr, const char* file, int line) {
  if (!cond) {
    ++g_failures;
    std::cerr << "[FAIL] " << file << ":" << line << ": " << expr << "\n";
  }
}

#define EXPECT_TRUE(x) Check(static_cast<bool>(x), #x, __FILE__, __LINE__)
#define EXPECT_FALSE(x) Check(!static_cast<bool>(x), "!(" #x ")", __FILE__, __LINE__)
#define EXPECT_EQ(a, b) Check((a) == (b), #a " == " #b, __FILE__, __LINE__)
#define EXPECT_NE(a, b) Check((a) != (b), #a " != " #b, __FILE__, __LINE__)
#define EXPECT_GT(a, b) Check((a) > (b), #a " > " #b, __FILE__, __LINE__)
#define EXPECT_GE(a, b) Check((a) >= (b), #a " >= " #b, __FILE__, __LINE__)
#define EXPECT_LE(a, b) Check((a) <= (b), #a " <= " #b, __FILE__, __LINE__)

using namespace cloakbrowser;

void TestAllSwitchesRegistered() {
  const auto& all = switches::AllSwitchNames();
  EXPECT_EQ(all.size(), 32u);
  std::set<std::string> unique;
  for (const char* name : all) {
    EXPECT_TRUE(name != nullptr && std::strlen(name) > 0);
    unique.insert(name);
    EXPECT_TRUE(switches::IsKnownSwitch(name));
  }
  EXPECT_EQ(unique.size(), 32u);

  // Verify every reverse-engineered switch is present and no vendor license
  // switches exist.
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-platform"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-platform-version"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-brand"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-brand-version"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-locale"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-screen-width"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-screen-height"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-taskbar-height"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-display-dpr"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-window-chrome"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-headless"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-hardware-concurrency"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-device-memory"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-max-touch-points"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-storage-quota"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-gpu-vendor"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-gpu-renderer"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-noise"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-sapi-voices"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-windows-font-metrics"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-battery"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-network"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-bluetooth"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-timezone"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-search-engine"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-allow-3p-cookies"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-portable-cookies"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-webrtc-ip"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-transparent-proxy"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-transparent-proxy-dns"));
  EXPECT_TRUE(switches::IsKnownSwitch("fingerprint-tables"));

  EXPECT_FALSE(switches::IsKnownSwitch("license-route"));
  EXPECT_FALSE(switches::IsKnownSwitch("license-through-proxy"));

  const char* argv[] = {
      "chrome",
      "--fingerprint=42424",
      "--fingerprint-platform=macos",
      "--fingerprint-portable-cookies",
      "--unknown-ignored-flag=xyz",
  };
  auto parsed = switches::ParseCommandLineArgs(5, argv);
  EXPECT_EQ(parsed.size(), 3u);
  EXPECT_EQ(parsed[switches::kFingerprint], "42424");
  EXPECT_EQ(parsed[switches::kFingerprintPlatform], "macos");
  EXPECT_EQ(parsed[switches::kFingerprintPortableCookies], "1");
}

void TestPrngDeterminismAndVariation() {
  SeededPrng a("42424", "windows", "gpu");
  SeededPrng b("42424", "windows", "gpu");
  SeededPrng c("42425", "windows", "gpu");
  SeededPrng d("42424", "macos", "gpu");
  SeededPrng e("42424", "windows", "screen");

  uint64_t a0 = a.NextUint64();
  uint64_t b0 = b.NextUint64();
  uint64_t c0 = c.NextUint64();
  uint64_t d0 = d.NextUint64();
  uint64_t e0 = e.NextUint64();

  EXPECT_EQ(a0, b0);
  EXPECT_NE(a0, c0);
  EXPECT_NE(a0, d0);
  EXPECT_NE(a0, e0);

  for (int i = 0; i < 100; ++i) {
    double v = a.NextDouble();
    EXPECT_GE(v, 0.0);
    EXPECT_TRUE(v < 1.0);
    int64_t r = a.RangeInt(10, 20);
    EXPECT_GE(r, 10);
    EXPECT_LE(r, 20);
    double rd = a.RangeDouble(-2.5, 5.5);
    EXPECT_GE(rd, -2.5);
    EXPECT_TRUE(rd < 5.5);
  }

  // Weighted selection distribution check.
  SeededPrng w_rng("77777", "windows", "weights");
  int counts[3] = {0, 0, 0};
  const std::vector<double> weights = {0.1, 0.8, 0.1};
  for (int i = 0; i < 1000; ++i) {
    std::size_t idx = w_rng.PickWeighted(weights);
    EXPECT_TRUE(idx < 3);
    ++counts[idx];
  }
  EXPECT_GT(counts[1], 700);
}

void TestJsonParserAndDatasetLoading() {
  // Parser edge cases: escapes, unicode surrogate pair, nested objects, errors.
  JsonValue val;
  std::string err;
  EXPECT_TRUE(ParseJson(
      R"({"str":"hi\n\t\"\\\/\u0041\uD83D\uDE00","num":-12.5e2,"ok":true,"nil":null,"arr":[1,2,3]})",
      &val, &err));
  EXPECT_TRUE(val.IsObject());
  EXPECT_EQ(val.Find("num")->AsNumber(), -1250.0);
  EXPECT_EQ(val.Find("ok")->AsBool(), true);
  EXPECT_TRUE(val.Find("nil")->IsNull());
  EXPECT_EQ(val.Find("arr")->AsArray().size(), 3u);
  const std::string& decoded = val.Find("str")->AsString();
  EXPECT_TRUE(decoded.find('A') != std::string::npos);
  // U+1F600 UTF-8 is F0 9F 98 80
  EXPECT_TRUE(decoded.find("\xF0\x9F\x98\x80") != std::string::npos);

  EXPECT_FALSE(ParseJson("{invalid", &val, &err));
  EXPECT_FALSE(err.empty());

  // Load actual open-personas.json from repo data directory.
  const char* env_dataset = std::getenv("CLOAKBROWSER_TEST_DATASET");
  const std::string dataset_path =
      (env_dataset != nullptr && env_dataset[0] != '\0')
          ? std::string(env_dataset)
          : std::string("../../../../../cloakbrowser_open/data/open-personas.json");
  PersonaTables tables;
  err.clear();
  bool loaded = PersonaTables::LoadFromFile(dataset_path, &tables, &err);
  if (!loaded) {
    std::cerr << "LoadFromFile error: " << err << "\n";
  }
  EXPECT_TRUE(loaded);
  EXPECT_TRUE(tables.loaded_from_external());
  EXPECT_TRUE(tables.schema_version() == 1 || tables.schema_version() == 2);
  EXPECT_TRUE(tables.HasPlatform("windows"));
  EXPECT_TRUE(tables.HasPlatform("macos"));
  EXPECT_TRUE(tables.HasPlatform("linux"));
  EXPECT_GE(tables.GetPlatform("windows").fonts.size(), 40u);
  EXPECT_GE(tables.GetPlatform("macos").gpus.at("apple").size(), 6u);
  EXPECT_GE(tables.GetPlatform("windows").voices.size(), 5u);
  EXPECT_TRUE(tables.GetPlatform("windows").gpus.count("amd") > 0);
  EXPECT_EQ(tables.GetPlatform("windows").gpus.at("intel")[0].max_texture_size,
            16384u);

  // Extended top-level AMD + custom calibration JSON loading.
  const std::string ext_json = R"({
    "schema_version": 1,
    "amd": [["AMD Radeon RX 7900 XTX", "0x0000744C"]],
    "platforms": {
      "windows": {
        "textmetrics": {
          "Calibri": {"width_scale": 1.05}
        },
        "audio": {"gain_scale": 0.9999, "dc_offset": 0.0001, "noise_amplitude": 5e-7}
      }
    }
  })";
  PersonaTables ext_tables;
  EXPECT_TRUE(PersonaTables::LoadFromJsonString(ext_json, &ext_tables, &err));
  EXPECT_EQ(ext_tables.GetPlatform("windows").gpus.at("amd")[0].model,
            "AMD Radeon RX 7900 XTX");
  EXPECT_EQ(ext_tables.GetPlatform("windows").gpus.at("amd")[0].webgpu_arch,
            "rdna-3");
  EXPECT_TRUE(std::fabs(ext_tables.GetPlatform("windows")
                            .textmetrics.at("calibri")
                            .width_scale -
                        1.05) < 1e-9);
}

void TestPlatformCoherenceAndIdentity() {
  PersonaTables tables = PersonaTables::BuiltinDefaults();

  // Windows persona
  FingerprintConfig win(
      {{switches::kFingerprint, "42424"},
       {switches::kFingerprintPlatform, "windows"}},
      tables);
  EXPECT_TRUE(win.IsEnabled());
  EXPECT_EQ(win.NavigatorPlatform(), "Win32");
  EXPECT_TRUE(win.UserAgent().find("Windows NT 10.0") != std::string::npos);
  EXPECT_TRUE(win.UserAgent().find("HeadlessChrome") == std::string::npos);
  EXPECT_TRUE(win.UserAgent().find("Chrome/159.0.0.0") != std::string::npos);
  EXPECT_EQ(win.SecChUaPlatform(), "\"Windows\"");
  EXPECT_EQ(win.SecChUaPlatformVersion(), "\"15.0.0\"");
  EXPECT_EQ(win.Arch(), "x86");
  EXPECT_EQ(win.Bitness(), "64");
  EXPECT_EQ(win.SecChUaArch(), "\"x86\"");
  EXPECT_EQ(win.SecChUaBitness(), "\"64\"");
  EXPECT_EQ(win.SecChUa(),
            "\"Chromium\";v=\"159\", \"Not-A.Brand\";v=\"24\", "
            "\"Google Chrome\";v=\"159\"");
  EXPECT_EQ(win.SecChUaFullVersionList(),
            "\"Chromium\";v=\"159.0.8154.58\", "
            "\"Not-A.Brand\";v=\"24.0.0.0\", "
            "\"Google Chrome\";v=\"159.0.8154.58\"");
  EXPECT_TRUE(win.SecChUa().find("\"Not-A.Brand\";v=\"24\"") !=
              std::string::npos);
  EXPECT_TRUE(win.SecChUaFullVersionList().find(
                  "\"Not-A.Brand\";v=\"24.0.0.0\"") != std::string::npos);
  EXPECT_TRUE(win.GpuProfile().webgl_renderer.find("Direct3D11") !=
              std::string::npos);
  EXPECT_EQ(win.GpuProfile().max_texture_size, 16384u);
  EXPECT_TRUE(win.IsFontAllowed("Segoe UI"));
  EXPECT_TRUE(win.IsFontAllowed("Arial"));
  EXPECT_TRUE(win.IsFontAllowed("sans-serif"));
  EXPECT_FALSE(win.IsFontAllowed("Ubuntu Mono"));

  // Blink internal generic families must always bypass the font allowlist.
  const char* kGenericFonts[] = {
      "-webkit-standard", "-webkit-body",     "-webkit-serif",
      "-webkit-sans-serif", "-webkit-monospace", "-webkit-cursive",
      "-webkit-fantasy",  "-webkit-pictograph", "math",
      "fangsong",
  };
  for (const char* generic_font : kGenericFonts) {
    EXPECT_TRUE(win.IsFontAllowed(generic_font));
    EXPECT_TRUE(win.IsFontAllowed(std::string(generic_font) + " "));
  }

  // macOS persona
  FingerprintConfig mac(
      {{switches::kFingerprint, "42424"},
       {switches::kFingerprintPlatform, "macos"}},
      tables);
  EXPECT_EQ(mac.NavigatorPlatform(), "MacIntel");
  EXPECT_TRUE(mac.UserAgent().find("Macintosh; Intel Mac OS X") !=
              std::string::npos);
  EXPECT_EQ(mac.SecChUaPlatform(), "\"macOS\"");
  EXPECT_EQ(mac.Arch(), "arm");
  EXPECT_EQ(mac.Bitness(), "64");
  EXPECT_EQ(mac.SecChUaArch(), "\"arm\"");
  EXPECT_EQ(mac.GpuProfile().webgl_vendor, "Google Inc. (Apple)");
  EXPECT_EQ(mac.GpuProfile().webgpu_vendor, "apple");
  EXPECT_TRUE(mac.GpuProfile().webgl_renderer.find("ANGLE Metal Renderer: Apple") !=
              std::string::npos);
  EXPECT_TRUE(mac.IsFontAllowed("Helvetica Neue"));
  EXPECT_FALSE(mac.IsFontAllowed("Segoe UI"));

  // Linux persona
  FingerprintConfig lin(
      {{switches::kFingerprint, "42424"},
       {switches::kFingerprintPlatform, "linux"}},
      tables);
  EXPECT_EQ(lin.NavigatorPlatform(), "Linux x86_64");
  EXPECT_TRUE(lin.UserAgent().find("X11; Linux x86_64") != std::string::npos);
  EXPECT_EQ(lin.SecChUaPlatform(), "\"Linux\"");
  EXPECT_EQ(lin.Arch(), "x86");
  EXPECT_EQ(lin.Bitness(), "64");
  EXPECT_EQ(lin.SecChUaArch(), "\"x86\"");
  EXPECT_TRUE(lin.IsFontAllowed("DejaVu Sans"));
  EXPECT_FALSE(lin.IsFontAllowed("Segoe UI"));

  // Screen geometry coherence
  ScreenMetrics s = win.ScreenGeometry();
  EXPECT_GT(s.width, 0);
  EXPECT_GT(s.height, 0);
  EXPECT_EQ(s.avail_width, s.width);
  EXPECT_EQ(s.avail_height, s.height - s.taskbar_height);
  EXPECT_EQ(s.outer_width, s.width);
  EXPECT_EQ(s.outer_height, s.avail_height);
  EXPECT_EQ(s.inner_width, s.width);
  EXPECT_TRUE(s.inner_height > 0 && s.inner_height < s.outer_height);

  // Explicit overrides
  FingerprintConfig custom(
      {{switches::kFingerprint, "12345"},
       {switches::kFingerprintPlatform, "windows"},
       {switches::kFingerprintPlatformVersion, "19.0.0"},
       {switches::kFingerprintBrand, "Chromium"},
       {switches::kFingerprintBrandVersion, "160.0.1234.5"},
       {switches::kFingerprintLocale, "fr-FR"},
       {switches::kFingerprintScreenWidth, "2560"},
       {switches::kFingerprintScreenHeight, "1440"},
       {switches::kFingerprintTaskbarHeight, "40"},
       {switches::kFingerprintDisplayDpr, "1.5"},
       {switches::kFingerprintHardwareConcurrency, "16"},
       {switches::kFingerprintDeviceMemory, "32"},
       {switches::kFingerprintMaxTouchPoints, "5"},
       {switches::kFingerprintStorageQuota, "500000000000"},
       {switches::kFingerprintGpuVendor, "Google Inc. (NVIDIA)"},
       {switches::kFingerprintGpuRenderer, "ANGLE (NVIDIA, RTX 4090)"},
       {switches::kFingerprintTimezone, "Europe/Paris"},
       {switches::kFingerprintSearchEngine, "duckduckgo"},
       {switches::kFingerprintAllow3pCookies, "1"},
       {switches::kFingerprintPortableCookies, "1"},
       {switches::kFingerprintWebrtcIp, "203.0.113.42"},
       {switches::kFingerprintTransparentProxy, "socks5h://127.0.0.1:1080"},
       {switches::kFingerprintBattery, "charging:0.85"},
       {switches::kFingerprintNetwork, "wifi,4g,25,25.5"},
       {switches::kFingerprintBluetooth, "0"}},
      tables);

  EXPECT_EQ(custom.SecChUaPlatformVersion(), "\"19.0.0\"");
  EXPECT_TRUE(custom.UserAgent().find("Chrome/160.0.0.0") != std::string::npos);
  EXPECT_EQ(custom.Locale(), "fr-FR");
  EXPECT_EQ(custom.Languages()[0], "fr-FR");
  EXPECT_EQ(custom.Languages()[1], "fr");
  EXPECT_EQ(custom.ScreenGeometry().width, 2560);
  EXPECT_EQ(custom.ScreenGeometry().height, 1440);
  EXPECT_EQ(custom.ScreenGeometry().avail_height, 1400);
  EXPECT_TRUE(std::fabs(custom.ScreenGeometry().dpr - 1.5) < 1e-9);
  EXPECT_EQ(custom.HardwareProfile().hardware_concurrency, 16);
  EXPECT_EQ(custom.HardwareProfile().device_memory, 32);
  EXPECT_EQ(custom.HardwareProfile().max_touch_points, 5);
  EXPECT_EQ(custom.HardwareProfile().storage_quota_bytes, 500000000000ULL);
  EXPECT_EQ(custom.GpuProfile().webgl_vendor, "Google Inc. (NVIDIA)");
  EXPECT_EQ(custom.GpuProfile().webgpu_vendor, "nvidia");
  EXPECT_EQ(custom.Timezone(), "Europe/Paris");
  EXPECT_EQ(custom.SearchEngine(), "duckduckgo");
  EXPECT_TRUE(custom.AllowThirdPartyCookies());
  EXPECT_TRUE(custom.PortableCookiesEnabled());
  EXPECT_EQ(custom.PortableCookieKey(),
            "cloakbrowser-open-portable-cookie-key-v1");
  EXPECT_EQ(custom.WebRtcIp(), "203.0.113.42");
  EXPECT_EQ(custom.TransparentProxy(), "socks5h://127.0.0.1:1080");
  EXPECT_TRUE(custom.TransparentProxyDns());
  EXPECT_TRUE(custom.BatteryPersona().charging);
  EXPECT_TRUE(std::fabs(custom.BatteryPersona().level - 0.85) < 1e-9);
  EXPECT_EQ(custom.NetworkPersona().type, "wifi");
  EXPECT_EQ(custom.NetworkPersona().rtt_ms, 25);
  EXPECT_TRUE(std::fabs(custom.NetworkPersona().downlink_mbps - 25.5) < 1e-9);
  EXPECT_FALSE(custom.BluetoothAvailable());

  // Portable cookie key empty when disabled.
  EXPECT_FALSE(win.PortableCookiesEnabled());
  EXPECT_EQ(win.PortableCookieKey(), "");
}

void TestCanvasRgbaNoise() {
  PersonaTables tables = PersonaTables::BuiltinDefaults();
  FingerprintConfig seed_a(
      {{switches::kFingerprint, "11111"},
       {switches::kFingerprintPlatform, "windows"}},
      tables);
  FingerprintConfig seed_b(
      {{switches::kFingerprint, "99999"},
       {switches::kFingerprintPlatform, "windows"}},
      tables);
  FingerprintConfig no_noise(
      {{switches::kFingerprint, "11111"},
       {switches::kFingerprintPlatform, "windows"},
       {switches::kFingerprintNoise, "0"}},
      tables);

  constexpr std::size_t kW = 32;
  constexpr std::size_t kH = 32;
  std::vector<uint8_t> original(kW * kH * 4, 0);
  for (std::size_t i = 0; i < kW * kH; ++i) {
    original[i * 4 + 0] = static_cast<uint8_t>((i * 7) % 256);
    original[i * 4 + 1] = static_cast<uint8_t>((i * 13) % 256);
    original[i * 4 + 2] = static_cast<uint8_t>((i * 29) % 256);
    original[i * 4 + 3] = (i % 5 == 0) ? 0 : 255;  // mix transparent & opaque
  }

  std::vector<uint8_t> buf_a1 = original;
  std::vector<uint8_t> buf_a2 = original;
  std::vector<uint8_t> buf_b = original;
  std::vector<uint8_t> buf_off = original;

  seed_a.ApplyCanvasRgbaNoise(buf_a1.data(), kW, kH, 0xCAFEBABEULL);
  seed_a.ApplyCanvasRgbaNoise(buf_a2.data(), kW, kH, 0xCAFEBABEULL);
  seed_b.ApplyCanvasRgbaNoise(buf_b.data(), kW, kH, 0xCAFEBABEULL);
  no_noise.ApplyCanvasRgbaNoise(buf_off.data(), kW, kH, 0xCAFEBABEULL);

  // Identical across repeated calls with same seed & content.
  EXPECT_EQ(buf_a1, buf_a2);
  // Disabled noise leaves pixels untouched.
  EXPECT_EQ(buf_off, original);
  // Different seeds produce different outputs.
  EXPECT_NE(buf_a1, buf_b);
  // Perturbed relative to original, bounded by <= 1 per RGB channel, alpha
  // and transparent pixels untouched.
  int changed = 0;
  for (std::size_t i = 0; i < kW * kH; ++i) {
    EXPECT_EQ(buf_a1[i * 4 + 3], original[i * 4 + 3]);
    for (int ch = 0; ch < 3; ++ch) {
      int diff = std::abs(static_cast<int>(buf_a1[i * 4 + ch]) -
                          static_cast<int>(original[i * 4 + ch]));
      EXPECT_LE(diff, 1);
      if (original[i * 4 + 3] == 0) {
        EXPECT_EQ(diff, 0);
      }
      if (diff > 0) {
        ++changed;
      }
    }
  }
  EXPECT_GT(changed, 0);
}

void TestClientRectTextMetricAndAudio() {
  PersonaTables tables = PersonaTables::BuiltinDefaults();
  FingerprintConfig cfg_a(
      {{switches::kFingerprint, "55555"},
       {switches::kFingerprintPlatform, "windows"}},
      tables);
  FingerprintConfig cfg_b(
      {{switches::kFingerprint, "66666"},
       {switches::kFingerprintPlatform, "windows"}},
      tables);

  // ClientRect determinism & variation
  double x1 = 10.0, y1 = 20.0, w1 = 200.0, h1 = 40.0;
  double x2 = 10.0, y2 = 20.0, w2 = 200.0, h2 = 40.0;
  double xb = 10.0, yb = 20.0, wb = 200.0, hb = 40.0;
  cfg_a.AdjustClientRect(x1, y1, w1, h1);
  cfg_a.AdjustClientRect(x2, y2, w2, h2);
  cfg_b.AdjustClientRect(xb, yb, wb, hb);
  EXPECT_EQ(x1, x2);
  EXPECT_EQ(w1, w2);
  EXPECT_NE(x1, xb);
  EXPECT_TRUE(std::fabs(x1 - 10.0) <= 0.0041);
  EXPECT_TRUE(std::fabs(w1 - 200.0) <= 0.0041);

  // TextMetric calibration + deterministic sub-pixel shaping
  double mw1 = 100.0;
  double mw2 = 100.0;
  double mwb = 100.0;
  cfg_a.AdjustTextMetric("Calibri", "Hello world", mw1);
  cfg_a.AdjustTextMetric("Calibri", "Hello world", mw2);
  cfg_b.AdjustTextMetric("Calibri", "Hello world", mwb);
  EXPECT_EQ(mw1, mw2);
  EXPECT_NE(mw1, mwb);
  // Calibri default width_scale is 0.996 -> ~99.6
  EXPECT_TRUE(std::fabs(mw1 - 99.6) < 0.01);

  // AudioBuffer calibration + seed variation
  std::vector<float> audio_orig(1024);
  for (std::size_t i = 0; i < audio_orig.size(); ++i) {
    audio_orig[i] = std::sin(static_cast<float>(i) * 0.1f) * 0.5f;
  }
  std::vector<float> audio_a1 = audio_orig;
  std::vector<float> audio_a2 = audio_orig;
  std::vector<float> audio_b = audio_orig;
  cfg_a.AdjustAudioBuffer(audio_a1.data(), audio_a1.size());
  cfg_a.AdjustAudioBuffer(audio_a2.data(), audio_a2.size());
  cfg_b.AdjustAudioBuffer(audio_b.data(), audio_b.size());
  EXPECT_EQ(audio_a1, audio_a2);
  EXPECT_NE(audio_a1, audio_orig);
  EXPECT_NE(audio_a1, audio_b);
  for (std::size_t i = 0; i < audio_orig.size(); ++i) {
    EXPECT_TRUE(std::fabs(audio_a1[i] - audio_orig[i]) < 1e-4f);
  }
}

void TestFirstCallTimingVoicesMediaAndChildSerialization() {
  PersonaTables tables = PersonaTables::BuiltinDefaults();
  FingerprintConfig cfg(
      {{switches::kFingerprint, "88888"},
       {switches::kFingerprintPlatform, "windows"},
       {switches::kFingerprintTimezone, "America/Chicago"},
       {switches::kFingerprintPortableCookies, "1"},
       {switches::kFingerprintBattery, "laptop"},
       {switches::kFingerprintWebrtcIp, "198.51.100.7"},
       {switches::kFingerprintTables,
        "/opt/cloakbrowser/open-personas.json"}},
      tables);

  // One-shot cold-start latency per FirstCallKind.
  int vc1 = cfg.FirstCallDelayMs(FirstCallKind::kWebCodecsVideoEncoder);
  int vc2 = cfg.FirstCallDelayMs(FirstCallKind::kWebCodecsVideoEncoder);
  int gpu1 = cfg.FirstCallDelayMs(FirstCallKind::kWebGpuAdapter);
  int gpu2 = cfg.FirstCallDelayMs(FirstCallKind::kWebGpuAdapter);
  EXPECT_GT(vc1, 0);
  EXPECT_EQ(vc2, 0);
  EXPECT_GT(gpu1, 0);
  EXPECT_EQ(gpu2, 0);

  // Voices & media devices populated deterministically.
  auto voices = cfg.SpeechVoices();
  EXPECT_GE(voices.size(), 2u);
  auto devs = cfg.MediaDevices();
  EXPECT_EQ(devs.size(), 3u);
  EXPECT_EQ(devs[0].device_id.size(), 64u);
  EXPECT_EQ(devs[0].group_id, devs[1].group_id);  // audio in/out share group

  // Child switch serialization round-trip!
  auto serialized = cfg.SerializeChildSwitches();
  EXPECT_FALSE(serialized.empty());
  std::map<std::string, std::string> child_map;
  bool serialized_tables_path = false;
  for (const auto& [k, v] : serialized) {
    EXPECT_TRUE(switches::IsKnownSwitch(k));
    child_map[k] = v;
    if (k == switches::kFingerprintTables &&
        v == "/opt/cloakbrowser/open-personas.json") {
      serialized_tables_path = true;
    }
  }
  EXPECT_TRUE(serialized_tables_path);
  EXPECT_EQ(cfg.TablesPath(), "/opt/cloakbrowser/open-personas.json");
  FingerprintConfig child(child_map, tables);
  EXPECT_EQ(child.TablesPath(), cfg.TablesPath());
  EXPECT_EQ(child.Seed(), cfg.Seed());
  EXPECT_EQ(child.Platform(), cfg.Platform());
  EXPECT_EQ(child.UserAgent(), cfg.UserAgent());
  EXPECT_EQ(child.ScreenGeometry().width, cfg.ScreenGeometry().width);
  EXPECT_EQ(child.ScreenGeometry().height, cfg.ScreenGeometry().height);
  EXPECT_EQ(child.HardwareProfile().hardware_concurrency,
            cfg.HardwareProfile().hardware_concurrency);
  EXPECT_EQ(child.GpuProfile().webgl_renderer, cfg.GpuProfile().webgl_renderer);
  EXPECT_EQ(child.Timezone(), cfg.Timezone());
  EXPECT_EQ(child.WebRtcIp(), cfg.WebRtcIp());
  EXPECT_EQ(child.PortableCookieKey(), cfg.PortableCookieKey());
  EXPECT_EQ(child.BatteryPersona().charging, cfg.BatteryPersona().charging);
  EXPECT_TRUE(std::fabs(child.BatteryPersona().level -
                        cfg.BatteryPersona().level) < 1e-9);
}

void TestTransparentProxyHostAndDnsSuppression() {
  PersonaTables tables = PersonaTables::BuiltinDefaults();

  // Default/disabled config never suppresses and has no proxy host.
  FingerprintConfig disabled({}, tables);
  EXPECT_FALSE(disabled.IsEnabled());
  EXPECT_EQ(disabled.TransparentProxyHost(), "");
  EXPECT_FALSE(disabled.ShouldSuppressDirectDns("example.com"));

  // Plain HTTP proxy (DNS override off by default) must not suppress DNS.
  FingerprintConfig http_proxy(
      {{switches::kFingerprint, "77777"},
       {switches::kFingerprintTransparentProxy,
        "http://user:pass@Proxy.Example.com:8080"}},
      tables);
  EXPECT_EQ(http_proxy.TransparentProxyHost(), "Proxy.Example.com");
  EXPECT_FALSE(http_proxy.TransparentProxyDns());
  EXPECT_FALSE(http_proxy.ShouldSuppressDirectDns("example.com"));

  // Explicit proxy DNS enables selective suppression.
  FingerprintConfig proxy_dns(
      {{switches::kFingerprint, "77777"},
       {switches::kFingerprintTransparentProxy,
        "socks5h://user:p@ss@proxy.example.com:1080"},
       {switches::kFingerprintTransparentProxyDns, "1"}},
      tables);
  EXPECT_EQ(proxy_dns.TransparentProxyHost(), "proxy.example.com");
  EXPECT_TRUE(proxy_dns.TransparentProxyDns());
  EXPECT_TRUE(proxy_dns.ShouldSuppressDirectDns("example.com"));
  EXPECT_TRUE(proxy_dns.ShouldSuppressDirectDns("sub.example.com"));
  EXPECT_TRUE(proxy_dns.ShouldSuppressDirectDns("notlocalhost.example"));
  EXPECT_FALSE(proxy_dns.ShouldSuppressDirectDns("proxy.example.com"));
  EXPECT_FALSE(proxy_dns.ShouldSuppressDirectDns("PROXY.EXAMPLE.COM"));
  EXPECT_FALSE(proxy_dns.ShouldSuppressDirectDns(""));
  EXPECT_FALSE(proxy_dns.ShouldSuppressDirectDns("localhost"));
  EXPECT_FALSE(proxy_dns.ShouldSuppressDirectDns("LOCALHOST"));
  EXPECT_FALSE(proxy_dns.ShouldSuppressDirectDns("foo.localhost"));
  EXPECT_FALSE(proxy_dns.ShouldSuppressDirectDns("127.0.0.1"));
  EXPECT_FALSE(proxy_dns.ShouldSuppressDirectDns("127.0.0.2"));
  EXPECT_FALSE(proxy_dns.ShouldSuppressDirectDns("::1"));
  EXPECT_FALSE(proxy_dns.ShouldSuppressDirectDns("[::1]"));

  // SOCKS5h auto-enables proxy DNS and supports IPv6 proxy hosts + credentials.
  FingerprintConfig ipv6_proxy(
      {{switches::kFingerprint, "77777"},
       {switches::kFingerprintTransparentProxy,
        "socks5h://user:pass@[2001:db8::10]:1080/path"}},
      tables);
  EXPECT_EQ(ipv6_proxy.TransparentProxyHost(), "2001:db8::10");
  EXPECT_TRUE(ipv6_proxy.TransparentProxyDns());
  EXPECT_TRUE(ipv6_proxy.ShouldSuppressDirectDns("example.com"));
  EXPECT_FALSE(ipv6_proxy.ShouldSuppressDirectDns("2001:db8::10"));
  EXPECT_FALSE(ipv6_proxy.ShouldSuppressDirectDns("[2001:DB8::10]"));
  EXPECT_FALSE(ipv6_proxy.ShouldSuppressDirectDns("[::1]"));
  EXPECT_FALSE(ipv6_proxy.ShouldSuppressDirectDns("localhost"));
}

void TestSingletonThreadSafety() {
  FingerprintConfig::ResetForTesting();
  EXPECT_FALSE(FingerprintConfig::Get().IsEnabled());
  // When disabled, fonts stay native (all allowed) and first-call returns 0.
  EXPECT_TRUE(FingerprintConfig::Get().IsFontAllowed("AnyCustomSystemFont"));
  EXPECT_EQ(
      FingerprintConfig::Get().FirstCallDelayMs(FirstCallKind::kWebGpuAdapter),
      0);

  FingerprintConfig::Initialize(
      {{switches::kFingerprint, "31415"},
       {switches::kFingerprintPlatform, "macos"}});
  EXPECT_TRUE(FingerprintConfig::Get().IsEnabled());
  EXPECT_EQ(FingerprintConfig::Get().Platform(), "macos");

  // Concurrently invoke FirstCallDelayMs from 8 threads: exactly ONE thread
  // must observe a positive cold-start delay!
  std::atomic<int> nonzero_count{0};
  std::vector<std::thread> threads;
  for (int i = 0; i < 8; ++i) {
    threads.emplace_back([&nonzero_count]() {
      int delay = FingerprintConfig::Get().FirstCallDelayMs(
          FirstCallKind::kWebCodecsVideoEncoder);
      if (delay > 0) {
        nonzero_count.fetch_add(1, std::memory_order_relaxed);
      }
      // Exercise concurrent read-only accessors.
      (void)FingerprintConfig::Get().UserAgent();
      (void)FingerprintConfig::Get().GpuProfile();
      (void)FingerprintConfig::Get().IsFontAllowed("Helvetica");
    });
  }
  for (auto& t : threads) {
    t.join();
  }
  EXPECT_EQ(nonzero_count.load(), 1);
  FingerprintConfig::ResetForTesting();
}

}  // namespace

int main() {
  TestAllSwitchesRegistered();
  TestPrngDeterminismAndVariation();
  TestJsonParserAndDatasetLoading();
  TestPlatformCoherenceAndIdentity();
  TestCanvasRgbaNoise();
  TestClientRectTextMetricAndAudio();
  TestFirstCallTimingVoicesMediaAndChildSerialization();
  TestTransparentProxyHostAndDnsSuppression();
  TestSingletonThreadSafety();

  if (g_failures == 0) {
    std::cout << "[PASS] All cloakbrowser C++17 core tests passed.\n";
    return 0;
  }
  std::cerr << "[FAIL] " << g_failures << " assertion(s) failed.\n";
  return 1;
}
