// Copyright 2026 CloakBrowser Open Contributors
// SPDX-License-Identifier: MIT

#include "fingerprint_config.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <iomanip>
#include <limits>
#include <mutex>
#include <sstream>

#include "prng.h"

namespace cloakbrowser {

namespace {

std::mutex& SingletonMutex() {
  static std::mutex mutex;
  return mutex;
}

std::string GetSwitch(const std::map<std::string, std::string>& switches,
                      const char* name) {
  auto it = switches.find(name);
  return it == switches.end() ? std::string() : it->second;
}

bool HasSwitch(const std::map<std::string, std::string>& switches,
               const char* name) {
  return switches.find(name) != switches.end();
}

bool ParseBoolValue(const std::string& val, bool default_val) {
  if (val.empty()) {
    return default_val;
  }
  std::string lower = PersonaTables::NormalizeLower(val);
  if (lower == "1" || lower == "true" || lower == "yes" || lower == "on") {
    return true;
  }
  if (lower == "0" || lower == "false" || lower == "no" || lower == "off") {
    return false;
  }
  return default_val;
}

bool ParseIntValue(const std::string& val, int* out) {
  if (val.empty()) {
    return false;
  }
  char* end = nullptr;
  long parsed = std::strtol(val.c_str(), &end, 10);
  if (end == val.c_str() || *end != '\0' ||
      parsed < std::numeric_limits<int>::min() ||
      parsed > std::numeric_limits<int>::max()) {
    return false;
  }
  *out = static_cast<int>(parsed);
  return true;
}

bool ParseUint64Value(const std::string& val, uint64_t* out) {
  if (val.empty() || val[0] == '-') {
    return false;
  }
  char* end = nullptr;
  unsigned long long parsed = std::strtoull(val.c_str(), &end, 10);
  if (end == val.c_str() || *end != '\0') {
    return false;
  }
  *out = static_cast<uint64_t>(parsed);
  return true;
}

bool ParseDoubleValue(const std::string& val, double* out) {
  if (val.empty()) {
    return false;
  }
  char* end = nullptr;
  double parsed = std::strtod(val.c_str(), &end);
  if (end == val.c_str() || *end != '\0' || !std::isfinite(parsed)) {
    return false;
  }
  *out = parsed;
  return true;
}

std::string ExtractMajorVersion(const std::string& version) {
  std::size_t dot = version.find('.');
  std::string major = (dot == std::string::npos) ? version : version.substr(0, dot);
  if (major.empty()) {
    return "159";
  }
  for (unsigned char c : major) {
    if (!std::isdigit(c)) {
      return "159";
    }
  }
  return major;
}

std::string FormatDeviceHash(SeededPrng* prng) {
  std::ostringstream oss;
  oss << std::hex << std::setfill('0');
  for (int i = 0; i < 4; ++i) {
    oss << std::setw(16) << prng->NextUint64();
  }
  return oss.str();
}

std::string BuildAngleRenderer(const std::string& platform,
                               const GpuEntry& entry) {
  if (entry.vendor_key == "apple") {
    return "ANGLE (Apple, ANGLE Metal Renderer: Apple " + entry.model +
           ", Unspecified Version)";
  }
  if (platform == "windows") {
    std::string label = "Intel";
    if (entry.vendor_key == "nvidia") {
      label = "NVIDIA";
    } else if (entry.vendor_key == "amd") {
      label = "AMD";
    }
    std::string id_part =
        entry.device_id.empty() ? "" : (" (" + entry.device_id + ")");
    return "ANGLE (" + label + ", " + entry.model + id_part +
           " Direct3D11 vs_5_0 ps_5_0, D3D11)";
  }
  // Linux
  if (entry.vendor_key == "nvidia") {
    return "ANGLE (NVIDIA Corporation, " + entry.model +
           "/PCIe/SSE2, OpenGL ES 3.2)";
  }
  if (entry.vendor_key == "amd") {
    return "ANGLE (AMD, " + entry.model + " (radeonsi, LLVM 18.1), OpenGL 4.6)";
  }
  return "ANGLE (Intel, Mesa " + entry.model + ", OpenGL 4.6)";
}

std::string BuildWebGlVendor(const std::string& platform,
                             const std::string& vendor_key) {
  if (vendor_key == "apple") {
    return "Google Inc. (Apple)";
  }
  if (vendor_key == "nvidia") {
    return platform == "linux" ? "Google Inc. (NVIDIA Corporation)"
                               : "Google Inc. (NVIDIA)";
  }
  if (vendor_key == "amd") {
    return "Google Inc. (AMD)";
  }
  return "Google Inc. (Intel)";
}

std::string InferWebGpuVendorFromString(const std::string& text) {
  std::string lower = PersonaTables::NormalizeLower(text);
  if (lower.find("apple") != std::string::npos) {
    return "apple";
  }
  if (lower.find("nvidia") != std::string::npos) {
    return "nvidia";
  }
  if (lower.find("amd") != std::string::npos ||
      lower.find("radeon") != std::string::npos) {
    return "amd";
  }
  return "intel";
}

std::vector<std::string> SplitString(const std::string& s, char delim) {
  std::vector<std::string> parts;
  std::size_t start = 0;
  while (start <= s.size()) {
    std::size_t pos = s.find(delim, start);
    if (pos == std::string::npos) {
      parts.push_back(s.substr(start));
      break;
    }
    parts.push_back(s.substr(start, pos - start));
    start = pos + 1;
  }
  return parts;
}

bool IsGenericCssFont(const std::string& lower_family) {
  return lower_family == "sans-serif" || lower_family == "serif" ||
         lower_family == "monospace" || lower_family == "cursive" ||
         lower_family == "fantasy" || lower_family == "system-ui" ||
         lower_family == "ui-sans-serif" || lower_family == "ui-serif" ||
         lower_family == "ui-monospace" || lower_family == "ui-rounded" ||
         lower_family == "emoji" || lower_family == "-webkit-standard" ||
         lower_family == "-webkit-body" || lower_family == "-webkit-serif" ||
         lower_family == "-webkit-sans-serif" ||
         lower_family == "-webkit-monospace" ||
         lower_family == "-webkit-cursive" ||
         lower_family == "-webkit-fantasy" ||
         lower_family == "-webkit-pictograph" || lower_family == "math" ||
         lower_family == "fangsong";
}

bool StartsWithView(std::string_view text, std::string_view prefix) {
  return text.size() >= prefix.size() &&
         text.compare(0, prefix.size(), prefix) == 0;
}

bool EndsWith(std::string_view text, std::string_view suffix) {
  return text.size() >= suffix.size() &&
         text.compare(text.size() - suffix.size(), suffix.size(), suffix) == 0;
}

std::string NormalizeHostForCompare(std::string_view raw_host) {
  std::string_view host = raw_host;
  while (!host.empty() &&
         std::isspace(static_cast<unsigned char>(host.front()))) {
    host.remove_prefix(1);
  }
  while (!host.empty() &&
         std::isspace(static_cast<unsigned char>(host.back()))) {
    host.remove_suffix(1);
  }
  if (host.size() >= 2 && host.front() == '[' && host.back() == ']') {
    host.remove_prefix(1);
    host.remove_suffix(1);
  }
  std::string normalized = PersonaTables::NormalizeLower(host);
  while (!normalized.empty() && normalized.back() == '.') {
    normalized.pop_back();
  }
  return normalized;
}

bool IsLoopbackHost(const std::string& normalized_host) {
  if (normalized_host == "::1" ||
      normalized_host == "0:0:0:0:0:0:0:1" ||
      normalized_host == "0000:0000:0000:0000:0000:0000:0000:0001") {
    return true;
  }
  if (StartsWithView(normalized_host, "::ffff:127.")) {
    return true;
  }
  if (StartsWithView(normalized_host, "127.") &&
      normalized_host.size() > 4) {
    for (std::size_t i = 4; i < normalized_host.size(); ++i) {
      const unsigned char c =
          static_cast<unsigned char>(normalized_host[i]);
      if (!std::isdigit(c) && c != '.') {
        return false;
      }
    }
    return true;
  }
  return false;
}

std::string ExtractProxyHost(std::string_view proxy) {
  std::string_view rest = proxy;
  while (!rest.empty() &&
         std::isspace(static_cast<unsigned char>(rest.front()))) {
    rest.remove_prefix(1);
  }
  while (!rest.empty() &&
         std::isspace(static_cast<unsigned char>(rest.back()))) {
    rest.remove_suffix(1);
  }
  const std::size_t scheme = rest.find("://");
  if (scheme != std::string_view::npos) {
    rest.remove_prefix(scheme + 3);
  }
  const std::size_t authority_end = rest.find_first_of("/?#");
  if (authority_end != std::string_view::npos) {
    rest = rest.substr(0, authority_end);
  }
  const std::size_t at = rest.rfind('@');
  if (at != std::string_view::npos) {
    rest.remove_prefix(at + 1);
  }
  if (rest.empty()) {
    return std::string();
  }
  if (rest.front() == '[') {
    const std::size_t close = rest.find(']');
    if (close != std::string_view::npos && close > 1) {
      return std::string(rest.substr(1, close - 1));
    }
    return std::string();
  }
  const std::size_t last_colon = rest.rfind(':');
  if (last_colon != std::string_view::npos &&
      rest.find(':') == last_colon) {
    const std::string_view maybe_port = rest.substr(last_colon + 1);
    bool all_digits = !maybe_port.empty();
    for (char c : maybe_port) {
      if (!std::isdigit(static_cast<unsigned char>(c))) {
        all_digits = false;
        break;
      }
    }
    if (all_digits) {
      rest = rest.substr(0, last_colon);
    }
  }
  return std::string(rest);
}

std::string ReplaceMajorInUa(const std::string& ua,
                             const std::string& major_version) {
  const std::string needle = "Chrome/";
  std::size_t pos = ua.find(needle);
  if (pos == std::string::npos) {
    return ua;
  }
  std::size_t start = pos + needle.size();
  std::size_t end = ua.find(' ', start);
  if (end == std::string::npos) {
    end = ua.size();
  }
  return ua.substr(0, start) + major_version + ".0.0.0" + ua.substr(end);
}

std::string FormatDoubleCompact(double v) {
  std::ostringstream oss;
  oss << std::setprecision(4) << v;
  return oss.str();
}

}  // namespace

FingerprintConfig::FingerprintConfig() {
  for (auto& flag : first_call_fired_) {
    flag.store(false, std::memory_order_relaxed);
  }
  Configure({}, PersonaTables::BuiltinDefaults());
}

FingerprintConfig::FingerprintConfig(
    const std::map<std::string, std::string>& cli_switches,
    const PersonaTables& tables) {
  for (auto& flag : first_call_fired_) {
    flag.store(false, std::memory_order_relaxed);
  }
  Configure(cli_switches, tables);
}

FingerprintConfig::FingerprintConfig(const FingerprintConfig& other)
    : enabled_(other.enabled_),
      seed_(other.seed_),
      platform_(other.platform_),
      platform_version_(other.platform_version_),
      brand_(other.brand_),
      brand_version_(other.brand_version_),
      major_version_(other.major_version_),
      locale_(other.locale_),
      tables_path_(other.tables_path_),
      user_agent_(other.user_agent_),
      navigator_platform_(other.navigator_platform_),
      arch_(other.arch_),
      bitness_(other.bitness_),
      languages_(other.languages_),
      screen_(other.screen_),
      hardware_(other.hardware_),
      gpu_(other.gpu_),
      noise_enabled_(other.noise_enabled_),
      sapi_voices_enabled_(other.sapi_voices_enabled_),
      windows_font_metrics_(other.windows_font_metrics_),
      voices_(other.voices_),
      media_devices_(other.media_devices_),
      allowed_fonts_(other.allowed_fonts_),
      allowed_fonts_lower_(other.allowed_fonts_lower_),
      textmetrics_(other.textmetrics_),
      audio_calibration_(other.audio_calibration_),
      canvas_calibration_(other.canvas_calibration_),
      battery_(other.battery_),
      battery_override_(other.battery_override_),
      network_(other.network_),
      bluetooth_available_(other.bluetooth_available_),
      timezone_(other.timezone_),
      webrtc_ip_(other.webrtc_ip_),
      transparent_proxy_(other.transparent_proxy_),
      transparent_proxy_dns_(other.transparent_proxy_dns_),
      portable_cookies_(other.portable_cookies_),
      allow_3p_cookies_(other.allow_3p_cookies_),
      search_engine_(other.search_engine_),
      first_call_delays_ms_(other.first_call_delays_ms_) {
  for (std::size_t i = 0; i < first_call_fired_.size(); ++i) {
    first_call_fired_[i].store(
        other.first_call_fired_[i].load(std::memory_order_acquire),
        std::memory_order_relaxed);
  }
}

FingerprintConfig& FingerprintConfig::operator=(
    const FingerprintConfig& other) {
  if (this == &other) {
    return *this;
  }
  enabled_ = other.enabled_;
  seed_ = other.seed_;
  platform_ = other.platform_;
  platform_version_ = other.platform_version_;
  brand_ = other.brand_;
  brand_version_ = other.brand_version_;
  major_version_ = other.major_version_;
  locale_ = other.locale_;
  tables_path_ = other.tables_path_;
  user_agent_ = other.user_agent_;
  navigator_platform_ = other.navigator_platform_;
  arch_ = other.arch_;
  bitness_ = other.bitness_;
  languages_ = other.languages_;
  screen_ = other.screen_;
  hardware_ = other.hardware_;
  gpu_ = other.gpu_;
  noise_enabled_ = other.noise_enabled_;
  sapi_voices_enabled_ = other.sapi_voices_enabled_;
  windows_font_metrics_ = other.windows_font_metrics_;
  voices_ = other.voices_;
  media_devices_ = other.media_devices_;
  allowed_fonts_ = other.allowed_fonts_;
  allowed_fonts_lower_ = other.allowed_fonts_lower_;
  textmetrics_ = other.textmetrics_;
  audio_calibration_ = other.audio_calibration_;
  canvas_calibration_ = other.canvas_calibration_;
  battery_ = other.battery_;
  battery_override_ = other.battery_override_;
  network_ = other.network_;
  bluetooth_available_ = other.bluetooth_available_;
  timezone_ = other.timezone_;
  webrtc_ip_ = other.webrtc_ip_;
  transparent_proxy_ = other.transparent_proxy_;
  transparent_proxy_dns_ = other.transparent_proxy_dns_;
  portable_cookies_ = other.portable_cookies_;
  allow_3p_cookies_ = other.allow_3p_cookies_;
  search_engine_ = other.search_engine_;
  first_call_delays_ms_ = other.first_call_delays_ms_;
  for (std::size_t i = 0; i < first_call_fired_.size(); ++i) {
    first_call_fired_[i].store(
        other.first_call_fired_[i].load(std::memory_order_acquire),
        std::memory_order_relaxed);
  }
  return *this;
}

FingerprintConfig::FingerprintConfig(FingerprintConfig&& other) noexcept
    : FingerprintConfig(static_cast<const FingerprintConfig&>(other)) {}

FingerprintConfig& FingerprintConfig::operator=(
    FingerprintConfig&& other) noexcept {
  return (*this = static_cast<const FingerprintConfig&>(other));
}

FingerprintConfig& FingerprintConfig::Get() {
  static FingerprintConfig instance;
  return instance;
}

void FingerprintConfig::Initialize(
    const std::map<std::string, std::string>& cli_switches) {
  PersonaTables tables = PersonaTables::BuiltinDefaults();
  std::string tables_path = GetSwitch(cli_switches, switches::kFingerprintTables);
  if (!tables_path.empty()) {
    PersonaTables loaded;
    if (PersonaTables::LoadFromFile(tables_path, &loaded)) {
      tables = std::move(loaded);
    }
  }
  Initialize(cli_switches, tables);
}

void FingerprintConfig::Initialize(
    const std::map<std::string, std::string>& cli_switches,
    const PersonaTables& tables) {
  std::lock_guard<std::mutex> lock(SingletonMutex());
  Get().Configure(cli_switches, tables);
}

void FingerprintConfig::ResetForTesting() {
  std::lock_guard<std::mutex> lock(SingletonMutex());
  Get().Configure({}, PersonaTables::BuiltinDefaults());
}

void FingerprintConfig::Configure(
    const std::map<std::string, std::string>& cli_switches,
    const PersonaTables& tables) {
  for (auto& flag : first_call_fired_) {
    flag.store(false, std::memory_order_relaxed);
  }

  enabled_ = false;
  for (const char* sw : switches::AllSwitchNames()) {
    if (HasSwitch(cli_switches, sw)) {
      enabled_ = true;
      break;
    }
  }

  tables_path_ = GetSwitch(cli_switches, switches::kFingerprintTables);

  // 1. Seed & platform.
  seed_ = GetSwitch(cli_switches, switches::kFingerprint);
  if (seed_.empty()) {
    seed_ = "42424";
  }

  std::string requested_platform =
      PersonaTables::NormalizeLower(GetSwitch(cli_switches, switches::kFingerprintPlatform));
  if (requested_platform == "win" || requested_platform == "win32") {
    requested_platform = "windows";
  } else if (requested_platform == "mac" || requested_platform == "darwin" ||
             requested_platform == "osx") {
    requested_platform = "macos";
  }
  if (requested_platform.empty() || !tables.HasPlatform(requested_platform)) {
    platform_ = "windows";
  } else {
    platform_ = requested_platform;
  }

  const PlatformTable& pt = tables.GetPlatform(platform_);

  // 2. Brand, version, platform version, UA.
  brand_ = GetSwitch(cli_switches, switches::kFingerprintBrand);
  if (brand_.empty()) {
    brand_ = "Google Chrome";
  }

  brand_version_ = GetSwitch(cli_switches, switches::kFingerprintBrandVersion);
  if (brand_version_.empty()) {
    brand_version_ = std::to_string(pt.major_version) + ".0.8154.58";
  }
  major_version_ = ExtractMajorVersion(brand_version_);

  platform_version_ =
      GetSwitch(cli_switches, switches::kFingerprintPlatformVersion);
  if (platform_version_.empty()) {
    platform_version_ = pt.default_platform_version;
  }

  arch_ = pt.default_arch;
  bitness_ = pt.default_bitness;
  navigator_platform_ = pt.navigator_platform;
  user_agent_ = ReplaceMajorInUa(pt.user_agent, major_version_);

  // 3. Locale & timezone.
  SeededPrng locale_rng(seed_, platform_, "locale");
  const LocaleProfile& lp = locale_rng.Pick(pt.locale_profiles);
  locale_ = lp.locale;
  timezone_ = lp.timezone;
  languages_ = lp.languages;

  std::string locale_override = GetSwitch(cli_switches, switches::kFingerprintLocale);
  if (!locale_override.empty()) {
    locale_ = locale_override;
    languages_.clear();
    languages_.push_back(locale_override);
    std::size_t dash = locale_override.find('-');
    if (dash != std::string::npos) {
      languages_.push_back(locale_override.substr(0, dash));
    }
    if (PersonaTables::NormalizeLower(locale_override).rfind("en", 0) != 0) {
      languages_.push_back("en");
    }
  }

  std::string tz_override = GetSwitch(cli_switches, switches::kFingerprintTimezone);
  if (!tz_override.empty()) {
    timezone_ = tz_override;
  }

  // 4. Screen & window geometry.
  SeededPrng screen_rng(seed_, platform_, "screen");
  const ScreenOption& scr = screen_rng.Pick(pt.screens);
  screen_.width = scr.width;
  screen_.height = scr.height;
  if (scr.has_dpr) {
    screen_.dpr = scr.dpr;
  } else {
    SeededPrng dpr_rng(seed_, platform_, "dpr");
    screen_.dpr = dpr_rng.Pick(pt.dprs);
  }
  {
    SeededPrng tb_rng(seed_, platform_, "taskbar");
    screen_.taskbar_height = tb_rng.Pick(pt.taskbar_heights);
  }
  int parsed_int = 0;
  double parsed_double = 0.0;
  if (ParseIntValue(GetSwitch(cli_switches, switches::kFingerprintScreenWidth),
                    &parsed_int) &&
      parsed_int >= 320) {
    screen_.width = parsed_int;
  }
  if (ParseIntValue(GetSwitch(cli_switches, switches::kFingerprintScreenHeight),
                    &parsed_int) &&
      parsed_int >= 240) {
    screen_.height = parsed_int;
  }
  if (ParseIntValue(GetSwitch(cli_switches, switches::kFingerprintTaskbarHeight),
                    &parsed_int) &&
      parsed_int >= 0 && parsed_int < screen_.height) {
    screen_.taskbar_height = parsed_int;
  }
  if (ParseDoubleValue(GetSwitch(cli_switches, switches::kFingerprintDisplayDpr),
                       &parsed_double) &&
      parsed_double > 0.0 && parsed_double <= 8.0) {
    screen_.dpr = parsed_double;
  }
  screen_.window_chrome = ParseBoolValue(
      GetSwitch(cli_switches, switches::kFingerprintWindowChrome), true);
  screen_.headless_spoof = ParseBoolValue(
      GetSwitch(cli_switches, switches::kFingerprintHeadless), true);

  screen_.avail_width = screen_.width;
  screen_.avail_height = std::max(240, screen_.height - screen_.taskbar_height);
  screen_.outer_width = screen_.width;
  screen_.outer_height = screen_.avail_height;
  screen_.inner_width = screen_.width;
  const int chrome_overhead =
      screen_.window_chrome ? (platform_ == "windows" ? 121 : 90) : 0;
  screen_.inner_height = std::max(200, screen_.outer_height - chrome_overhead);
  screen_.color_depth = 24;

  // 5. Hardware & storage quota.
  {
    SeededPrng hc_rng(seed_, platform_, "hc");
    hardware_.hardware_concurrency = hc_rng.Pick(pt.hardware_concurrency);
    SeededPrng mem_rng(seed_, platform_, "memory");
    hardware_.device_memory = mem_rng.Pick(pt.device_memory);
    hardware_.max_touch_points = 0;

    static const std::vector<uint64_t> kQuotaTiers = {
        153600000000ULL,  // ~60% of 256 GB
        307200000000ULL,  // ~60% of 512 GB
        614400000000ULL,  // ~60% of 1 TB
    };
    SeededPrng quota_rng(seed_, platform_, "storage-quota");
    hardware_.storage_quota_bytes = quota_rng.Pick(kQuotaTiers);
  }
  if (ParseIntValue(
          GetSwitch(cli_switches, switches::kFingerprintHardwareConcurrency),
          &parsed_int) &&
      parsed_int > 0) {
    hardware_.hardware_concurrency = parsed_int;
  }
  if (ParseIntValue(GetSwitch(cli_switches, switches::kFingerprintDeviceMemory),
                    &parsed_int) &&
      parsed_int > 0) {
    hardware_.device_memory = parsed_int;
  }
  if (ParseIntValue(
          GetSwitch(cli_switches, switches::kFingerprintMaxTouchPoints),
          &parsed_int) &&
      parsed_int >= 0) {
    hardware_.max_touch_points = parsed_int;
  }
  uint64_t parsed_u64 = 0;
  if (ParseUint64Value(
          GetSwitch(cli_switches, switches::kFingerprintStorageQuota),
          &parsed_u64) &&
      parsed_u64 > 0) {
    hardware_.storage_quota_bytes = parsed_u64;
  }

  // 6. GPU profile (WebGL + WebGPU coherent).
  {
    std::vector<std::string> vendor_keys;
    std::vector<double> weights;
    for (const auto& [vk, entries] : pt.gpus) {
      if (entries.empty()) {
        continue;
      }
      vendor_keys.push_back(vk);
      auto wit = pt.gpu_vendor_weights.find(vk);
      weights.push_back(wit != pt.gpu_vendor_weights.end() ? wit->second : 1.0);
    }
    SeededPrng vendor_rng(seed_, platform_, "gpu-vendor");
    std::size_t v_idx = vendor_rng.PickWeighted(weights);
    const std::string& chosen_vendor = vendor_keys[v_idx];
    const auto& candidates = pt.gpus.at(chosen_vendor);
    SeededPrng model_rng(seed_, platform_, "gpu-model");
    const GpuEntry& chosen = model_rng.Pick(candidates);

    gpu_.vendor_key = chosen.vendor_key;
    gpu_.model = chosen.model;
    gpu_.device_id = chosen.device_id;
    gpu_.webgl_vendor = BuildWebGlVendor(platform_, chosen.vendor_key);
    gpu_.webgl_renderer = BuildAngleRenderer(platform_, chosen);
    gpu_.webgpu_vendor = chosen.webgpu_vendor.empty() ? chosen.vendor_key
                                                      : chosen.webgpu_vendor;
    gpu_.webgpu_arch = chosen.webgpu_arch;
    gpu_.max_texture_size = chosen.max_texture_size;
  }
  std::string gpu_vendor_override =
      GetSwitch(cli_switches, switches::kFingerprintGpuVendor);
  if (!gpu_vendor_override.empty()) {
    gpu_.webgl_vendor = gpu_vendor_override;
    gpu_.webgpu_vendor = InferWebGpuVendorFromString(gpu_vendor_override);
  }
  std::string gpu_renderer_override =
      GetSwitch(cli_switches, switches::kFingerprintGpuRenderer);
  if (!gpu_renderer_override.empty()) {
    gpu_.webgl_renderer = gpu_renderer_override;
    gpu_.model = gpu_renderer_override;
    if (gpu_vendor_override.empty()) {
      gpu_.webgpu_vendor = InferWebGpuVendorFromString(gpu_renderer_override);
    }
  }

  // 7. Noise, SAPI voices, Windows font metrics.
  noise_enabled_ =
      ParseBoolValue(GetSwitch(cli_switches, switches::kFingerprintNoise), true);
  sapi_voices_enabled_ = ParseBoolValue(
      GetSwitch(cli_switches, switches::kFingerprintSapiVoices), true);
  windows_font_metrics_ = ParseBoolValue(
      GetSwitch(cli_switches, switches::kFingerprintWindowsFontMetrics),
      platform_ == "windows");

  // 8. Font allowlist (deterministic per-seed subset).
  allowed_fonts_ = pt.fonts;
  if (allowed_fonts_.size() > 8) {
    SeededPrng fonts_rng(seed_, platform_, "fonts");
    int max_drop = std::min(3, static_cast<int>(allowed_fonts_.size()) - 5);
    int drop = static_cast<int>(fonts_rng.RangeInt(0, max_drop));
    for (int i = 0; i < drop; ++i) {
      std::size_t idx = static_cast<std::size_t>(
          fonts_rng.RangeInt(0, static_cast<int64_t>(allowed_fonts_.size() - 1)));
      // Keep essential core families always present.
      std::string low = PersonaTables::NormalizeLower(allowed_fonts_[idx]);
      if (low == "arial" || low == "times new roman" || low == "helvetica" ||
          low == "dejavu sans") {
        continue;
      }
      allowed_fonts_.erase(allowed_fonts_.begin() +
                           static_cast<std::ptrdiff_t>(idx));
    }
  }
  allowed_fonts_lower_.clear();
  for (const std::string& f : allowed_fonts_) {
    allowed_fonts_lower_.insert(PersonaTables::NormalizeLower(f));
  }
  textmetrics_ = pt.textmetrics;
  audio_calibration_ = pt.audio_calibration;
  canvas_calibration_ = pt.canvas_calibration;

  // 9. SpeechSynthesis voices.
  voices_.clear();
  if (sapi_voices_enabled_ && !pt.voices.empty()) {
    std::vector<SpeechVoice> pool = pt.voices;
    SeededPrng v_rng(seed_, platform_, "voices");
    if (pool.size() > 3) {
      std::size_t keep = static_cast<std::size_t>(v_rng.RangeInt(
          static_cast<int64_t>(std::max<std::size_t>(2, pool.size() / 2)),
          static_cast<int64_t>(pool.size())));
      // Deterministic Fisher-Yates shuffle then take first |keep|.
      for (std::size_t i = pool.size() - 1; i > 0; --i) {
        std::size_t j =
            static_cast<std::size_t>(v_rng.RangeInt(0, static_cast<int64_t>(i)));
        std::swap(pool[i], pool[j]);
      }
      pool.resize(keep);
    }
    voices_ = std::move(pool);
  }

  // 10. Media devices with deterministic per-seed hex device/group IDs.
  media_devices_.clear();
  {
    SeededPrng md_rng(seed_, platform_, "media-devices");
    std::string shared_audio_group = FormatDeviceHash(&md_rng);
    for (const MediaDeviceTemplate& tmpl : pt.media_devices) {
      MediaDeviceInfo info;
      info.kind = tmpl.kind;
      info.label = tmpl.label;
      info.device_id = FormatDeviceHash(&md_rng);
      info.group_id = (tmpl.kind == "videoinput") ? FormatDeviceHash(&md_rng)
                                                  : shared_audio_group;
      media_devices_.push_back(std::move(info));
    }
  }

  // 11. Battery, Network, Bluetooth.
  {
    SeededPrng bat_rng(seed_, platform_, "battery");
    battery_.enabled = true;
    if (platform_ == "macos") {
      battery_.charging = bat_rng.NextDouble() < 0.65;
      battery_.level =
          battery_.charging
              ? std::round(bat_rng.RangeDouble(0.70, 1.0) * 100.0) / 100.0
              : std::round(bat_rng.RangeDouble(0.35, 0.92) * 100.0) / 100.0;
      battery_.charging_time_sec =
          battery_.charging ? (battery_.level >= 0.99 ? 0.0 : 1800.0) : -1.0;
      battery_.discharging_time_sec =
          battery_.charging ? -1.0
                            : static_cast<double>(bat_rng.RangeInt(7200, 28800));
    } else {
      battery_.charging = true;
      battery_.level = 1.0;
      battery_.charging_time_sec = 0.0;
      battery_.discharging_time_sec = -1.0;
    }
    battery_override_ = GetSwitch(cli_switches, switches::kFingerprintBattery);
    std::string bat_override = PersonaTables::NormalizeLower(battery_override_);
    if (bat_override == "0" || bat_override == "false" ||
        bat_override == "off") {
      battery_.enabled = false;
    } else if (bat_override == "desktop") {
      battery_.charging = true;
      battery_.level = 1.0;
      battery_.charging_time_sec = 0.0;
      battery_.discharging_time_sec = -1.0;
    } else if (bat_override == "laptop") {
      battery_.charging = false;
      battery_.level = 0.78;
      battery_.charging_time_sec = -1.0;
      battery_.discharging_time_sec = 14400.0;
    } else if (bat_override.rfind("charging:", 0) == 0) {
      double lvl = 1.0;
      if (ParseDoubleValue(bat_override.substr(9), &lvl)) {
        battery_.charging = true;
        battery_.level = std::clamp(lvl, 0.01, 1.0);
        battery_.charging_time_sec = (battery_.level >= 0.99) ? 0.0 : 1800.0;
        battery_.discharging_time_sec = -1.0;
      }
    }
  }

  {
    SeededPrng net_rng(seed_, platform_, "network");
    network_.enabled = true;
    network_.type = (platform_ == "macos") ? "wifi" : "ethernet";
    network_.effective_type = "4g";
    static const std::vector<int> kRtts = {50, 50, 100};
    network_.rtt_ms = net_rng.Pick(kRtts);
    network_.downlink_mbps = 10.0;
    network_.save_data = false;

    std::string net_override =
        PersonaTables::NormalizeLower(GetSwitch(cli_switches, switches::kFingerprintNetwork));
    if (net_override == "0" || net_override == "false" ||
        net_override == "off") {
      network_.enabled = false;
    } else if (!net_override.empty() && net_override != "1" &&
               net_override != "true") {
      auto parts = SplitString(net_override, ',');
      if (parts.size() >= 1 && !parts[0].empty()) {
        if (parts[0] == "wifi" || parts[0] == "ethernet" ||
            parts[0] == "cellular") {
          network_.type = parts[0];
        } else {
          network_.effective_type = parts[0];
        }
      }
      if (parts.size() >= 2 && !parts[1].empty()) {
        network_.effective_type = parts[1];
      }
      if (parts.size() >= 3) {
        int rtt = 50;
        if (ParseIntValue(parts[2], &rtt) && rtt >= 0) {
          network_.rtt_ms = rtt;
        }
      }
      if (parts.size() >= 4) {
        double dl = 10.0;
        if (ParseDoubleValue(parts[3], &dl) && dl > 0.0) {
          network_.downlink_mbps = dl;
        }
      }
    }
  }

  bluetooth_available_ = ParseBoolValue(
      GetSwitch(cli_switches, switches::kFingerprintBluetooth), true);

  // 12. Search, cookies, WebRTC, transparent proxy.
  search_engine_ = GetSwitch(cli_switches, switches::kFingerprintSearchEngine);
  allow_3p_cookies_ = ParseBoolValue(
      GetSwitch(cli_switches, switches::kFingerprintAllow3pCookies), false);
  portable_cookies_ = ParseBoolValue(
      GetSwitch(cli_switches, switches::kFingerprintPortableCookies), false);
  webrtc_ip_ = GetSwitch(cli_switches, switches::kFingerprintWebrtcIp);
  transparent_proxy_ =
      GetSwitch(cli_switches, switches::kFingerprintTransparentProxy);
  bool default_proxy_dns =
      PersonaTables::NormalizeLower(transparent_proxy_).rfind("socks5h://", 0) == 0;
  transparent_proxy_dns_ = ParseBoolValue(
      GetSwitch(cli_switches, switches::kFingerprintTransparentProxyDns),
      default_proxy_dns);

  // 13. First-call cold-start latencies.
  {
    SeededPrng timing_rng(seed_, platform_, "first-call-timing");
    first_call_delays_ms_[static_cast<std::size_t>(
        FirstCallKind::kWebCodecsVideoEncoder)] =
        static_cast<int>(timing_rng.RangeInt(14, 46));
    first_call_delays_ms_[static_cast<std::size_t>(
        FirstCallKind::kWebGpuAdapter)] =
        static_cast<int>(timing_rng.RangeInt(20, 62));
  }
}

std::string FingerprintConfig::UserAgent() const { return user_agent_; }

std::string FingerprintConfig::NavigatorPlatform() const {
  return navigator_platform_;
}

std::vector<std::string> FingerprintConfig::Languages() const {
  return languages_;
}

std::string FingerprintConfig::SecChUa() const {
  return "\"Chromium\";v=\"" + major_version_ +
         "\", \"Not-A.Brand\";v=\"24\", \"" + brand_ + "\";v=\"" +
         major_version_ + "\"";
}

std::string FingerprintConfig::SecChUaFullVersionList() const {
  return "\"Chromium\";v=\"" + brand_version_ +
         "\", \"Not-A.Brand\";v=\"24.0.0.0\", \"" + brand_ + "\";v=\"" +
         brand_version_ + "\"";
}

std::string FingerprintConfig::SecChUaPlatform() const {
  if (platform_ == "macos") {
    return "\"macOS\"";
  }
  if (platform_ == "linux") {
    return "\"Linux\"";
  }
  return "\"Windows\"";
}

std::string FingerprintConfig::SecChUaPlatformVersion() const {
  return "\"" + platform_version_ + "\"";
}

std::string FingerprintConfig::SecChUaArch() const {
  return "\"" + arch_ + "\"";
}

std::string FingerprintConfig::SecChUaBitness() const {
  return "\"" + bitness_ + "\"";
}

void FingerprintConfig::ApplyCanvasRgbaNoise(uint8_t* rgba,
                                             std::size_t width,
                                             std::size_t height,
                                             uint64_t draw_hash) const {
  if (!enabled_ || !noise_enabled_ || rgba == nullptr || width == 0 ||
      height == 0) {
    return;
  }
  const std::size_t pixel_count = width * height;
  uint64_t base_seed = DeriveDomainSeed(seed_, platform_, "canvas-rgba");
  base_seed = Mix64(base_seed ^ draw_hash ^
                    (static_cast<uint64_t>(width) << 32) ^
                    static_cast<uint64_t>(height));
  SeededPrng rng(base_seed);

  // Choose sparse deterministic pixel indices (up to ~3% of canvas, capped at
  // 256 perturbations so large canvases remain fast and visually identical).
  std::size_t target_edits = std::max<std::size_t>(
      1, static_cast<std::size_t>(
             std::round(static_cast<double>(pixel_count) *
                        canvas_calibration_.noise_probability)));
  target_edits = std::min<std::size_t>(target_edits, 256);

  std::size_t applied = 0;
  std::size_t attempts = std::min<std::size_t>(pixel_count * 2, target_edits * 6);
  for (std::size_t attempt = 0; attempt < attempts && applied < target_edits;
       ++attempt) {
    std::size_t px = static_cast<std::size_t>(
        rng.RangeInt(0, static_cast<int64_t>(pixel_count - 1)));
    uint8_t* p = rgba + (px * 4);
    if (p[3] == 0) {
      continue;  // Never leak noise into fully transparent background pixels.
    }
    int channel = static_cast<int>(rng.NextUint64() % 3);  // R, G, or B
    int sign = (rng.NextUint64() & 1ULL) ? 1 : -1;
    int val = static_cast<int>(p[channel]);
    int next = val + sign;
    if (next < 0) {
      next = 1;
    } else if (next > 255) {
      next = 254;
    }
    p[channel] = static_cast<uint8_t>(next);
    ++applied;
  }

  // Fallback scan if random probes hit only transparent pixels.
  if (applied == 0) {
    for (std::size_t px = 0; px < pixel_count; ++px) {
      uint8_t* p = rgba + (px * 4);
      if (p[3] != 0) {
        int channel = static_cast<int>(rng.NextUint64() % 3);
        int sign = (rng.NextUint64() & 1ULL) ? 1 : -1;
        int val = static_cast<int>(p[channel]);
        int next = std::clamp(val + sign, 0, 255);
        if (next == val) {
          next = (val == 0) ? 1 : 254;
        }
        p[channel] = static_cast<uint8_t>(next);
        break;
      }
    }
  }
}

void FingerprintConfig::AdjustClientRect(double& x,
                                         double& y,
                                         double& w,
                                         double& h) const {
  if (!enabled_ || !noise_enabled_) {
    return;
  }
  // Quantize inputs to 1/1000 px so identical layout boxes always get the same
  // deterministic sub-pixel offset for a given seed.
  int64_t q[4] = {
      static_cast<int64_t>(std::llround(x * 1000.0)),
      static_cast<int64_t>(std::llround(y * 1000.0)),
      static_cast<int64_t>(std::llround(w * 1000.0)),
      static_cast<int64_t>(std::llround(h * 1000.0)),
  };
  uint64_t key = HashBytes(q, sizeof(q),
                           DeriveDomainSeed(seed_, platform_, "client-rects"));
  SeededPrng rng(key);
  constexpr double kMaxDelta = 0.004;
  x += rng.RangeDouble(-kMaxDelta, kMaxDelta);
  y += rng.RangeDouble(-kMaxDelta, kMaxDelta);
  if (w > 0.0) {
    w = std::max(0.001, w + rng.RangeDouble(-kMaxDelta, kMaxDelta));
  }
  if (h > 0.0) {
    h = std::max(0.001, h + rng.RangeDouble(-kMaxDelta, kMaxDelta));
  }
}

void FingerprintConfig::AdjustTextMetric(const std::string& font_family,
                                         const std::string& text,
                                         double& width) const {
  if (!enabled_ || width <= 0.0) {
    return;
  }
  std::string lower_family = PersonaTables::NormalizeLower(font_family);
  if (windows_font_metrics_ || platform_ == "macos") {
    auto it = textmetrics_.find(lower_family);
    if (it != textmetrics_.end()) {
      width *= it->second.width_scale;
    }
  }
  if (noise_enabled_) {
    uint64_t salt = DeriveDomainSeed(seed_, platform_, "text-metric");
    uint64_t h = HashString(lower_family, salt);
    h = HashString(text, h);
    SeededPrng rng(h);
    constexpr double kMaxSubpixel = 0.0025;
    width = std::max(0.001, width + rng.RangeDouble(-kMaxSubpixel, kMaxSubpixel));
  }
}

void FingerprintConfig::AdjustAudioBuffer(float* samples,
                                          std::size_t count) const {
  if (!enabled_ || samples == nullptr || count == 0) {
    return;
  }
  const double gain = audio_calibration_.gain_scale;
  const double dc = audio_calibration_.dc_offset;
  const double amp = noise_enabled_ ? audio_calibration_.noise_amplitude : 0.0;

  uint64_t base = DeriveDomainSeed(seed_, platform_, "audio-buffer");
  SeededPrng rng(Mix64(base ^ static_cast<uint64_t>(count)));

  // Apply smooth deterministic per-seed micro-calibration to active samples.
  const double phase = rng.RangeDouble(0.0, 6.283185307179586);
  const double freq = rng.RangeDouble(0.001, 0.015);

  for (std::size_t i = 0; i < count; ++i) {
    float orig = samples[i];
    if (!std::isfinite(orig)) {
      continue;
    }
    double v = static_cast<double>(orig) * gain + dc;
    if (amp > 0.0 && std::fabs(orig) > 1.0e-9f) {
      v += amp * std::sin(phase + static_cast<double>(i) * freq);
    }
    if (orig >= -1.0f && orig <= 1.0f) {
      v = std::clamp(v, -1.0, 1.0);
    }
    samples[i] = static_cast<float>(v);
  }
}

int FingerprintConfig::FirstCallDelayMs(FirstCallKind kind) const {
  if (!enabled_) {
    return 0;
  }
  std::size_t idx = static_cast<std::size_t>(kind);
  if (idx >= first_call_fired_.size()) {
    return 0;
  }
  bool already_fired =
      first_call_fired_[idx].exchange(true, std::memory_order_acq_rel);
  return already_fired ? 0 : first_call_delays_ms_[idx];
}

bool FingerprintConfig::IsFontAllowed(const std::string& family) const {
  if (!enabled_) {
    return true;
  }
  std::string lower = PersonaTables::NormalizeLower(family);
  // Trim optional surrounding quotes or whitespace.
  while (!lower.empty() &&
         (lower.front() == ' ' || lower.front() == '"' || lower.front() == '\'')) {
    lower.erase(lower.begin());
  }
  while (!lower.empty() &&
         (lower.back() == ' ' || lower.back() == '"' || lower.back() == '\'')) {
    lower.pop_back();
  }
  if (lower.empty() || IsGenericCssFont(lower)) {
    return true;
  }
  return allowed_fonts_lower_.find(lower) != allowed_fonts_lower_.end();
}

std::string FingerprintConfig::PortableCookieKey() const {
  return portable_cookies_ ? std::string(kDefaultPortableCookieKey)
                           : std::string();
}

std::string FingerprintConfig::TransparentProxyHost() const {
  return ExtractProxyHost(transparent_proxy_);
}

bool FingerprintConfig::ShouldSuppressDirectDns(std::string_view host) const {
  if (!enabled_ || transparent_proxy_.empty() || !transparent_proxy_dns_) {
    return false;
  }
  const std::string normalized_host = NormalizeHostForCompare(host);
  if (normalized_host.empty()) {
    return false;
  }
  if (normalized_host == "localhost" ||
      EndsWith(normalized_host, ".localhost")) {
    return false;
  }
  if (IsLoopbackHost(normalized_host)) {
    return false;
  }
  const std::string proxy_host =
      NormalizeHostForCompare(TransparentProxyHost());
  if (!proxy_host.empty() && normalized_host == proxy_host) {
    return false;
  }
  return true;
}

std::vector<std::pair<std::string, std::string>>
FingerprintConfig::SerializeChildSwitches() const {
  std::vector<std::pair<std::string, std::string>> out;
  if (!enabled_) {
    return out;
  }
  out.emplace_back(switches::kFingerprint, seed_);
  out.emplace_back(switches::kFingerprintPlatform, platform_);
  out.emplace_back(switches::kFingerprintPlatformVersion, platform_version_);
  out.emplace_back(switches::kFingerprintBrand, brand_);
  out.emplace_back(switches::kFingerprintBrandVersion, brand_version_);
  out.emplace_back(switches::kFingerprintLocale, locale_);
  out.emplace_back(switches::kFingerprintScreenWidth,
                   std::to_string(screen_.width));
  out.emplace_back(switches::kFingerprintScreenHeight,
                   std::to_string(screen_.height));
  out.emplace_back(switches::kFingerprintTaskbarHeight,
                   std::to_string(screen_.taskbar_height));
  out.emplace_back(switches::kFingerprintDisplayDpr,
                   FormatDoubleCompact(screen_.dpr));
  out.emplace_back(switches::kFingerprintWindowChrome,
                   screen_.window_chrome ? "1" : "0");
  out.emplace_back(switches::kFingerprintHeadless,
                   screen_.headless_spoof ? "1" : "0");
  out.emplace_back(switches::kFingerprintHardwareConcurrency,
                   std::to_string(hardware_.hardware_concurrency));
  out.emplace_back(switches::kFingerprintDeviceMemory,
                   std::to_string(hardware_.device_memory));
  out.emplace_back(switches::kFingerprintMaxTouchPoints,
                   std::to_string(hardware_.max_touch_points));
  out.emplace_back(switches::kFingerprintStorageQuota,
                   std::to_string(hardware_.storage_quota_bytes));
  out.emplace_back(switches::kFingerprintGpuVendor, gpu_.webgl_vendor);
  out.emplace_back(switches::kFingerprintGpuRenderer, gpu_.webgl_renderer);
  out.emplace_back(switches::kFingerprintNoise, noise_enabled_ ? "1" : "0");
  out.emplace_back(switches::kFingerprintSapiVoices,
                   sapi_voices_enabled_ ? "1" : "0");
  out.emplace_back(switches::kFingerprintWindowsFontMetrics,
                   windows_font_metrics_ ? "1" : "0");
  out.emplace_back(switches::kFingerprintBattery,
                   !battery_override_.empty() ? battery_override_
                                              : (battery_.enabled ? "1" : "0"));
  out.emplace_back(switches::kFingerprintNetwork,
                   network_.enabled
                       ? (network_.type + "," + network_.effective_type + "," +
                          std::to_string(network_.rtt_ms) + "," +
                          FormatDoubleCompact(network_.downlink_mbps))
                       : "0");
  out.emplace_back(switches::kFingerprintBluetooth,
                   bluetooth_available_ ? "1" : "0");
  out.emplace_back(switches::kFingerprintTimezone, timezone_);
  if (!search_engine_.empty()) {
    out.emplace_back(switches::kFingerprintSearchEngine, search_engine_);
  }
  if (allow_3p_cookies_) {
    out.emplace_back(switches::kFingerprintAllow3pCookies, "1");
  }
  if (portable_cookies_) {
    out.emplace_back(switches::kFingerprintPortableCookies, "1");
  }
  if (!webrtc_ip_.empty()) {
    out.emplace_back(switches::kFingerprintWebrtcIp, webrtc_ip_);
  }
  if (!transparent_proxy_.empty()) {
    out.emplace_back(switches::kFingerprintTransparentProxy,
                     transparent_proxy_);
  }
  if (transparent_proxy_dns_) {
    out.emplace_back(switches::kFingerprintTransparentProxyDns, "1");
  }
  if (!tables_path_.empty()) {
    out.emplace_back(switches::kFingerprintTables, tables_path_);
  }
  return out;
}

}  // namespace cloakbrowser
