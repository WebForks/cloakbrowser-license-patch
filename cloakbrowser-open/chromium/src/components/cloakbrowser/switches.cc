// Copyright 2026 CloakBrowser Open Contributors
// SPDX-License-Identifier: MIT

#include "switches.h"

#include <algorithm>
#include <cstring>

namespace cloakbrowser {
namespace switches {

const char kFingerprint[] = "fingerprint";
const char kFingerprintPlatform[] = "fingerprint-platform";
const char kFingerprintPlatformVersion[] = "fingerprint-platform-version";
const char kFingerprintBrand[] = "fingerprint-brand";
const char kFingerprintBrandVersion[] = "fingerprint-brand-version";
const char kFingerprintLocale[] = "fingerprint-locale";

const char kFingerprintScreenWidth[] = "fingerprint-screen-width";
const char kFingerprintScreenHeight[] = "fingerprint-screen-height";
const char kFingerprintTaskbarHeight[] = "fingerprint-taskbar-height";
const char kFingerprintDisplayDpr[] = "fingerprint-display-dpr";
const char kFingerprintWindowChrome[] = "fingerprint-window-chrome";
const char kFingerprintHeadless[] = "fingerprint-headless";

const char kFingerprintHardwareConcurrency[] =
    "fingerprint-hardware-concurrency";
const char kFingerprintDeviceMemory[] = "fingerprint-device-memory";
const char kFingerprintMaxTouchPoints[] = "fingerprint-max-touch-points";
const char kFingerprintStorageQuota[] = "fingerprint-storage-quota";

const char kFingerprintGpuVendor[] = "fingerprint-gpu-vendor";
const char kFingerprintGpuRenderer[] = "fingerprint-gpu-renderer";
const char kFingerprintNoise[] = "fingerprint-noise";

const char kFingerprintSapiVoices[] = "fingerprint-sapi-voices";
const char kFingerprintWindowsFontMetrics[] = "fingerprint-windows-font-metrics";
const char kFingerprintBattery[] = "fingerprint-battery";
const char kFingerprintNetwork[] = "fingerprint-network";
const char kFingerprintBluetooth[] = "fingerprint-bluetooth";

const char kFingerprintTimezone[] = "fingerprint-timezone";
const char kFingerprintSearchEngine[] = "fingerprint-search-engine";
const char kFingerprintAllow3pCookies[] = "fingerprint-allow-3p-cookies";
const char kFingerprintPortableCookies[] = "fingerprint-portable-cookies";

const char kFingerprintWebrtcIp[] = "fingerprint-webrtc-ip";
const char kFingerprintTransparentProxy[] = "fingerprint-transparent-proxy";
const char kFingerprintTransparentProxyDns[] =
    "fingerprint-transparent-proxy-dns";

const char kFingerprintTables[] = "fingerprint-tables";

const std::vector<const char*>& AllSwitchNames() {
  static const std::vector<const char*> kAll = {
      kFingerprint,
      kFingerprintPlatform,
      kFingerprintPlatformVersion,
      kFingerprintBrand,
      kFingerprintBrandVersion,
      kFingerprintLocale,
      kFingerprintScreenWidth,
      kFingerprintScreenHeight,
      kFingerprintTaskbarHeight,
      kFingerprintDisplayDpr,
      kFingerprintWindowChrome,
      kFingerprintHeadless,
      kFingerprintHardwareConcurrency,
      kFingerprintDeviceMemory,
      kFingerprintMaxTouchPoints,
      kFingerprintStorageQuota,
      kFingerprintGpuVendor,
      kFingerprintGpuRenderer,
      kFingerprintNoise,
      kFingerprintSapiVoices,
      kFingerprintWindowsFontMetrics,
      kFingerprintBattery,
      kFingerprintNetwork,
      kFingerprintBluetooth,
      kFingerprintTimezone,
      kFingerprintSearchEngine,
      kFingerprintAllow3pCookies,
      kFingerprintPortableCookies,
      kFingerprintWebrtcIp,
      kFingerprintTransparentProxy,
      kFingerprintTransparentProxyDns,
      kFingerprintTables,
  };
  return kAll;
}

bool IsKnownSwitch(std::string_view name) {
  const auto& all = AllSwitchNames();
  return std::any_of(all.begin(), all.end(), [name](const char* candidate) {
    return name == candidate;
  });
}

std::map<std::string, std::string> ParseCommandLineArgs(
    const std::vector<std::string>& args,
    bool include_unknown) {
  std::map<std::string, std::string> parsed;
  for (const std::string& raw : args) {
    std::string_view view(raw);
    if (view.size() < 3 || view[0] != '-' || view[1] != '-') {
      continue;
    }
    view.remove_prefix(2);
    std::size_t eq = view.find('=');
    std::string_view key = (eq == std::string_view::npos) ? view : view.substr(0, eq);
    std::string_view val =
        (eq == std::string_view::npos) ? std::string_view("1") : view.substr(eq + 1);
    if (!include_unknown && !IsKnownSwitch(key)) {
      continue;
    }
    parsed[std::string(key)] = std::string(val);
  }
  return parsed;
}

std::map<std::string, std::string> ParseCommandLineArgs(
    int argc,
    const char* const* argv,
    bool include_unknown) {
  std::vector<std::string> args;
  if (argc > 1 && argv != nullptr) {
    args.reserve(static_cast<std::size_t>(argc - 1));
    for (int i = 1; i < argc; ++i) {
      if (argv[i] != nullptr) {
        args.emplace_back(argv[i]);
      }
    }
  }
  return ParseCommandLineArgs(args, include_unknown);
}

}  // namespace switches
}  // namespace cloakbrowser
