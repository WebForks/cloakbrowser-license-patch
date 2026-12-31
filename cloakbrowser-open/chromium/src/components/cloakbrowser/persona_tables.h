// Copyright 2026 CloakBrowser Open Contributors
// SPDX-License-Identifier: MIT

#ifndef COMPONENTS_CLOAKBROWSER_PERSONA_TABLES_H_
#define COMPONENTS_CLOAKBROWSER_PERSONA_TABLES_H_

#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

#include "switches.h"

namespace cloakbrowser {

// Dependency-free JSON value representation used by the open persona loader.
class CLOAKBROWSER_EXPORT JsonValue {
 public:
  enum class Type { kNull, kBool, kNumber, kString, kArray, kObject };

  using Array = std::vector<JsonValue>;
  using Object = std::map<std::string, JsonValue>;

  JsonValue() = default;
  explicit JsonValue(bool b) : type_(Type::kBool), bool_val_(b) {}
  explicit JsonValue(double n) : type_(Type::kNumber), num_val_(n) {}
  explicit JsonValue(std::string s)
      : type_(Type::kString), str_val_(std::move(s)) {}
  explicit JsonValue(Array a) : type_(Type::kArray), arr_val_(std::move(a)) {}
  explicit JsonValue(Object o) : type_(Type::kObject), obj_val_(std::move(o)) {}

  Type type() const { return type_; }
  bool IsNull() const { return type_ == Type::kNull; }
  bool IsBool() const { return type_ == Type::kBool; }
  bool IsNumber() const { return type_ == Type::kNumber; }
  bool IsString() const { return type_ == Type::kString; }
  bool IsArray() const { return type_ == Type::kArray; }
  bool IsObject() const { return type_ == Type::kObject; }

  bool AsBool(bool fallback = false) const {
    return IsBool() ? bool_val_ : fallback;
  }
  double AsNumber(double fallback = 0.0) const {
    return IsNumber() ? num_val_ : fallback;
  }
  int AsInt(int fallback = 0) const {
    return IsNumber() ? static_cast<int>(num_val_) : fallback;
  }
  const std::string& AsString() const { return str_val_; }
  const Array& AsArray() const { return arr_val_; }
  const Object& AsObject() const { return obj_val_; }

  const JsonValue* Find(const std::string& key) const;

 private:
  Type type_ = Type::kNull;
  bool bool_val_ = false;
  double num_val_ = 0.0;
  std::string str_val_;
  Array arr_val_;
  Object obj_val_;
};

// Parses UTF-8 JSON into |out|. Returns false and fills |error| on failure.
CLOAKBROWSER_EXPORT bool ParseJson(std::string_view input,
                                   JsonValue* out,
                                   std::string* error = nullptr);

struct GpuEntry {
  std::string vendor_key;  // "apple", "intel", "nvidia", "amd"
  std::string model;
  std::string device_id;
  std::string webgpu_vendor;
  std::string webgpu_arch;
  uint32_t max_texture_size = 16384;
};

struct ScreenOption {
  int width = 1920;
  int height = 1080;
  double dpr = 1.0;
  bool has_dpr = false;
};

struct SpeechVoice {
  std::string name;
  std::string lang;
  bool local_service = true;
};

struct MediaDeviceTemplate {
  std::string kind;   // "audioinput", "audiooutput", "videoinput"
  std::string label;  // Exposed only after permission grant
  double weight = 1.0;
};

struct LocaleProfile {
  std::string locale;
  std::string timezone;
  std::vector<std::string> languages;
};

struct TextMetricCalibration {
  std::string font_family;
  double width_scale = 1.0;
  double ascent_delta = 0.0;
  double descent_delta = 0.0;
};

struct AudioCalibration {
  double gain_scale = 1.0;
  double dc_offset = 0.0;
  double noise_amplitude = 1.0e-6;
};

struct CanvasCalibration {
  double noise_probability = 0.05;
  int max_channel_delta = 1;
};

struct PlatformTable {
  int major_version = 159;
  std::string user_agent;
  std::string navigator_platform;
  std::string default_platform_version;
  std::string default_arch;
  std::string default_bitness = "64";
  std::vector<ScreenOption> screens;
  std::vector<int> taskbar_heights;
  std::vector<double> dprs;
  std::vector<int> hardware_concurrency;
  std::vector<int> device_memory;
  std::map<std::string, std::vector<GpuEntry>> gpus;
  std::map<std::string, double> gpu_vendor_weights;
  std::vector<std::string> fonts;
  std::vector<SpeechVoice> voices;
  std::vector<MediaDeviceTemplate> media_devices;
  std::vector<LocaleProfile> locale_profiles;
  std::unordered_map<std::string, TextMetricCalibration> textmetrics;
  AudioCalibration audio_calibration;
  CanvasCalibration canvas_calibration;
};

// Runtime store for open persona tables (JSON-loaded or built-in defaults).
// No encryption, no license handshake, no remote endpoints.
class CLOAKBROWSER_EXPORT PersonaTables {
 public:
  PersonaTables();

  // Returns a complete, coherent built-in persona table covering Windows,
  // macOS, and Linux so the browser always works even without an external file.
  static PersonaTables BuiltinDefaults();

  // Loads an open persona JSON document (either the open-personas.json
  // schema_version=1 format or extended top-level table sections), merging
  // over BuiltinDefaults() so omitted optional sections retain safe defaults.
  static bool LoadFromJsonString(std::string_view json_text,
                                 PersonaTables* out,
                                 std::string* error = nullptr);

  static bool LoadFromFile(const std::string& path,
                           PersonaTables* out,
                           std::string* error = nullptr);

  bool HasPlatform(std::string_view platform) const;
  const PlatformTable& GetPlatform(std::string_view platform) const;
  int schema_version() const { return schema_version_; }
  bool loaded_from_external() const { return loaded_from_external_; }

  static std::string NormalizeLower(std::string_view input);

 private:
  int schema_version_ = 1;
  bool loaded_from_external_ = false;
  std::map<std::string, PlatformTable> platforms_;
};

}  // namespace cloakbrowser

#endif  // COMPONENTS_CLOAKBROWSER_PERSONA_TABLES_H_
