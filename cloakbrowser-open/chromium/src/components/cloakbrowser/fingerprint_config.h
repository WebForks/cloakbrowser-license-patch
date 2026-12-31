// Copyright 2026 CloakBrowser Open Contributors
// SPDX-License-Identifier: MIT

#ifndef COMPONENTS_CLOAKBROWSER_FINGERPRINT_CONFIG_H_
#define COMPONENTS_CLOAKBROWSER_FINGERPRINT_CONFIG_H_

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <unordered_set>
#include <utility>
#include <vector>

#include "persona_tables.h"
#include "switches.h"

namespace cloakbrowser {

struct ScreenMetrics {
  int width = 1920;
  int height = 1080;
  int avail_width = 1920;
  int avail_height = 1032;
  int taskbar_height = 48;
  double dpr = 1.0;
  int outer_width = 1920;
  int outer_height = 1032;
  int inner_width = 1920;
  int inner_height = 911;
  int color_depth = 24;
  bool window_chrome = true;
  bool headless_spoof = true;
};

struct HardwareSpec {
  int hardware_concurrency = 8;
  int device_memory = 8;
  int max_touch_points = 0;
  uint64_t storage_quota_bytes = 300ULL * 1024ULL * 1024ULL * 1024ULL;
};

struct GpuSpec {
  std::string vendor_key;
  std::string model;
  std::string device_id;
  std::string webgl_vendor;
  std::string webgl_renderer;
  std::string webgpu_vendor;
  std::string webgpu_arch;
  uint32_t max_texture_size = 16384;
};

struct MediaDeviceInfo {
  std::string kind;
  std::string label;
  std::string device_id;
  std::string group_id;
};

struct BatteryInfo {
  bool enabled = true;
  bool charging = true;
  double level = 1.0;
  double charging_time_sec = 0.0;
  double discharging_time_sec = 0.0;  // <= 0 indicates Infinity when charging
};

struct NetworkInfo {
  bool enabled = true;
  std::string type = "wifi";
  std::string effective_type = "4g";
  int rtt_ms = 50;
  double downlink_mbps = 10.0;
  bool save_data = false;
};

enum class FirstCallKind : std::size_t {
  kWebCodecsVideoEncoder = 0,
  kWebGpuAdapter = 1,
};

// Thread-safe process configuration resolving all fingerprint personas,
// rendering perturbations, sensor stubs, and child-process CLI forwarding.
class CLOAKBROWSER_EXPORT FingerprintConfig {
 public:
  static constexpr const char kDefaultPortableCookieKey[] =
      "cloakbrowser-open-portable-cookie-key-v1";

  FingerprintConfig();
  FingerprintConfig(const std::map<std::string, std::string>& cli_switches,
                    const PersonaTables& tables);
  FingerprintConfig(const FingerprintConfig& other);
  FingerprintConfig& operator=(const FingerprintConfig& other);
  FingerprintConfig(FingerprintConfig&& other) noexcept;
  FingerprintConfig& operator=(FingerprintConfig&& other) noexcept;
  ~FingerprintConfig() = default;

  // Process-wide thread-safe singleton accessor.
  static FingerprintConfig& Get();

  // Initializes the process singleton from parsed CLI switches (automatically
  // loading --fingerprint-tables if specified, else BuiltinDefaults()).
  static void Initialize(const std::map<std::string, std::string>& cli_switches);
  static void Initialize(const std::map<std::string, std::string>& cli_switches,
                         const PersonaTables& tables);
  static void ResetForTesting();

  bool IsEnabled() const { return enabled_; }
  const std::string& Seed() const { return seed_; }
  const std::string& Platform() const { return platform_; }
  const std::string& PlatformVersion() const { return platform_version_; }
  const std::string& Brand() const { return brand_; }
  const std::string& BrandVersion() const { return brand_version_; }
  const std::string& MajorVersion() const { return major_version_; }
  const std::string& Arch() const { return arch_; }
  const std::string& Bitness() const { return bitness_; }
  const std::string& Locale() const { return locale_; }
  const std::string& TablesPath() const { return tables_path_; }

  // User-Agent & Client Hints.
  std::string UserAgent() const;
  std::string NavigatorPlatform() const;
  std::vector<std::string> Languages() const;
  std::string SecChUa() const;
  std::string SecChUaFullVersionList() const;
  std::string SecChUaPlatform() const;
  std::string SecChUaPlatformVersion() const;
  std::string SecChUaArch() const;
  std::string SecChUaBitness() const;

  // Display, Hardware, and GPU profiles.
  ScreenMetrics ScreenGeometry() const { return screen_; }
  HardwareSpec HardwareProfile() const { return hardware_; }
  GpuSpec GpuProfile() const { return gpu_; }

  // Rendering, geometry, text metrics, and audio adjustments.
  bool NoiseEnabled() const { return noise_enabled_; }
  bool WindowsFontMetricsEnabled() const { return windows_font_metrics_; }
  void ApplyCanvasRgbaNoise(uint8_t* rgba,
                            std::size_t width,
                            std::size_t height,
                            uint64_t draw_hash) const;
  void AdjustClientRect(double& x, double& y, double& w, double& h) const;
  void AdjustTextMetric(const std::string& font_family,
                        const std::string& text,
                        double& width) const;
  void AdjustAudioBuffer(float* samples, std::size_t count) const;

  // Cold-start latency simulation: returns a deterministic seeded latency (ms)
  // on the first invocation per FirstCallKind, and 0 on all subsequent calls.
  int FirstCallDelayMs(FirstCallKind kind) const;

  // Voices, media devices, and font allowlist.
  bool SapiVoicesEnabled() const { return sapi_voices_enabled_; }
  std::vector<SpeechVoice> SpeechVoices() const { return voices_; }
  std::vector<MediaDeviceInfo> MediaDevices() const { return media_devices_; }
  bool IsFontAllowed(const std::string& family) const;
  const std::vector<std::string>& AllowedFonts() const {
    return allowed_fonts_;
  }

  // Sensors & connectivity.
  BatteryInfo BatteryPersona() const { return battery_; }
  NetworkInfo NetworkPersona() const { return network_; }
  bool BluetoothAvailable() const { return bluetooth_available_; }

  // Timezone, search, cookies, WebRTC, and transparent proxy.
  const std::string& Timezone() const { return timezone_; }
  const std::string& WebRtcIp() const { return webrtc_ip_; }
  const std::string& TransparentProxy() const { return transparent_proxy_; }
  // Extracts the proxy server hostname/IP from TransparentProxy(), stripping
  // any scheme, credentials, port, path, and IPv6 brackets.
  std::string TransparentProxyHost() const;
  bool TransparentProxyDns() const { return transparent_proxy_dns_; }
  // Returns true only when fingerprint mode is enabled, proxied DNS is active,
  // and |host| is a remote name that must not be resolved via direct local DNS.
  bool ShouldSuppressDirectDns(std::string_view host) const;
  bool PortableCookiesEnabled() const { return portable_cookies_; }
  std::string PortableCookieKey() const;
  bool AllowThirdPartyCookies() const { return allow_3p_cookies_; }
  const std::string& SearchEngine() const { return search_engine_; }

  // Serializes resolved switches (name without "--", value) for forwarding from
  // the browser process to renderer, GPU, and utility child processes.
  std::vector<std::pair<std::string, std::string>> SerializeChildSwitches()
      const;

 private:
  void Configure(const std::map<std::string, std::string>& cli_switches,
                 const PersonaTables& tables);

  bool enabled_ = false;
  std::string seed_ = "42424";
  std::string platform_ = "windows";
  std::string platform_version_ = "15.0.0";
  std::string brand_ = "Google Chrome";
  std::string brand_version_ = "159.0.8154.58";
  std::string major_version_ = "159";
  std::string locale_ = "en-US";
  std::string tables_path_;
  std::string user_agent_;
  std::string navigator_platform_;
  std::string arch_ = "x86";
  std::string bitness_ = "64";
  std::vector<std::string> languages_;

  ScreenMetrics screen_;
  HardwareSpec hardware_;
  GpuSpec gpu_;

  bool noise_enabled_ = true;
  bool sapi_voices_enabled_ = true;
  bool windows_font_metrics_ = true;

  std::vector<SpeechVoice> voices_;
  std::vector<MediaDeviceInfo> media_devices_;
  std::vector<std::string> allowed_fonts_;
  std::unordered_set<std::string> allowed_fonts_lower_;
  std::unordered_map<std::string, TextMetricCalibration> textmetrics_;
  AudioCalibration audio_calibration_;
  CanvasCalibration canvas_calibration_;

  BatteryInfo battery_;
  std::string battery_override_;
  NetworkInfo network_;
  bool bluetooth_available_ = true;

  std::string timezone_ = "America/Los_Angeles";
  std::string webrtc_ip_;
  std::string transparent_proxy_;
  bool transparent_proxy_dns_ = false;
  bool portable_cookies_ = false;
  bool allow_3p_cookies_ = false;
  std::string search_engine_;

  std::array<int, 2> first_call_delays_ms_{24, 34};
  mutable std::array<std::atomic<bool>, 2> first_call_fired_{};
};

}  // namespace cloakbrowser

#endif  // COMPONENTS_CLOAKBROWSER_FINGERPRINT_CONFIG_H_
