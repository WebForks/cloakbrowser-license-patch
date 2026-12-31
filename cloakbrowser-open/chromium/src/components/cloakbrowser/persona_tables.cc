// Copyright 2026 CloakBrowser Open Contributors
// SPDX-License-Identifier: MIT

#include "persona_tables.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <sstream>

namespace cloakbrowser {

namespace {

constexpr int kMaxJsonDepth = 64;

std::string InferWebGpuArch(const std::string& vendor_key,
                            const std::string& model) {
  std::string lower = PersonaTables::NormalizeLower(model);
  if (vendor_key == "apple") {
    if (lower.find("m3") != std::string::npos ||
        lower.find("m4") != std::string::npos ||
        lower.find("m5") != std::string::npos) {
      return "common-3";
    }
    return "common-2";
  }
  if (vendor_key == "nvidia") {
    if (lower.find("40") != std::string::npos ||
        lower.find("50") != std::string::npos) {
      return "ada";
    }
    if (lower.find("30") != std::string::npos) {
      return "ampere";
    }
    return "turing";
  }
  if (vendor_key == "amd") {
    if (lower.find("7") != std::string::npos ||
        lower.find("8") != std::string::npos) {
      return "rdna-3";
    }
    return "rdna-2";
  }
  // Intel
  if (lower.find("arc") != std::string::npos) {
    return "xe-lpg";
  }
  if (lower.find("iris") != std::string::npos ||
      lower.find("xe") != std::string::npos) {
    return "gen-12lp";
  }
  return "gen-9";
}

class JsonParser {
 public:
  explicit JsonParser(std::string_view input) : input_(input) {}

  bool Parse(JsonValue* out, std::string* error) {
    SkipWhitespace();
    if (!ParseValue(out, 0)) {
      if (error != nullptr) {
        *error = error_.empty() ? "invalid JSON" : error_;
      }
      return false;
    }
    SkipWhitespace();
    if (pos_ != input_.size()) {
      if (error != nullptr) {
        *error = "unexpected trailing characters after JSON root";
      }
      return false;
    }
    return true;
  }

 private:
  void SkipWhitespace() {
    while (pos_ < input_.size()) {
      unsigned char c = static_cast<unsigned char>(input_[pos_]);
      if (c == ' ' || c == '\t' || c == '\r' || c == '\n') {
        ++pos_;
      } else {
        break;
      }
    }
  }

  bool Fail(const std::string& msg) {
    if (error_.empty()) {
      std::ostringstream oss;
      oss << msg << " at offset " << pos_;
      error_ = oss.str();
    }
    return false;
  }

  bool ParseValue(JsonValue* out, int depth) {
    if (depth > kMaxJsonDepth) {
      return Fail("JSON nesting depth exceeded");
    }
    SkipWhitespace();
    if (pos_ >= input_.size()) {
      return Fail("unexpected end of JSON input");
    }
    char c = input_[pos_];
    if (c == '{') {
      return ParseObject(out, depth + 1);
    }
    if (c == '[') {
      return ParseArray(out, depth + 1);
    }
    if (c == '"') {
      std::string s;
      if (!ParseString(&s)) {
        return false;
      }
      *out = JsonValue(std::move(s));
      return true;
    }
    if (c == 't') {
      if (input_.substr(pos_, 4) == "true") {
        pos_ += 4;
        *out = JsonValue(true);
        return true;
      }
      return Fail("invalid literal");
    }
    if (c == 'f') {
      if (input_.substr(pos_, 5) == "false") {
        pos_ += 5;
        *out = JsonValue(false);
        return true;
      }
      return Fail("invalid literal");
    }
    if (c == 'n') {
      if (input_.substr(pos_, 4) == "null") {
        pos_ += 4;
        *out = JsonValue();
        return true;
      }
      return Fail("invalid literal");
    }
    if (c == '-' || (c >= '0' && c <= '9')) {
      return ParseNumber(out);
    }
    return Fail("unexpected token");
  }

  bool ParseObject(JsonValue* out, int depth) {
    ++pos_;  // '{'
    SkipWhitespace();
    JsonValue::Object obj;
    if (pos_ < input_.size() && input_[pos_] == '}') {
      ++pos_;
      *out = JsonValue(std::move(obj));
      return true;
    }
    while (pos_ < input_.size()) {
      SkipWhitespace();
      if (pos_ >= input_.size() || input_[pos_] != '"') {
        return Fail("expected object key string");
      }
      std::string key;
      if (!ParseString(&key)) {
        return false;
      }
      SkipWhitespace();
      if (pos_ >= input_.size() || input_[pos_] != ':') {
        return Fail("expected ':' after object key");
      }
      ++pos_;
      JsonValue val;
      if (!ParseValue(&val, depth)) {
        return false;
      }
      obj[std::move(key)] = std::move(val);
      SkipWhitespace();
      if (pos_ >= input_.size()) {
        return Fail("unterminated object");
      }
      if (input_[pos_] == '}') {
        ++pos_;
        *out = JsonValue(std::move(obj));
        return true;
      }
      if (input_[pos_] != ',') {
        return Fail("expected ',' or '}' in object");
      }
      ++pos_;
    }
    return Fail("unterminated object");
  }

  bool ParseArray(JsonValue* out, int depth) {
    ++pos_;  // '['
    SkipWhitespace();
    JsonValue::Array arr;
    if (pos_ < input_.size() && input_[pos_] == ']') {
      ++pos_;
      *out = JsonValue(std::move(arr));
      return true;
    }
    while (pos_ < input_.size()) {
      JsonValue elem;
      if (!ParseValue(&elem, depth)) {
        return false;
      }
      arr.push_back(std::move(elem));
      SkipWhitespace();
      if (pos_ >= input_.size()) {
        return Fail("unterminated array");
      }
      if (input_[pos_] == ']') {
        ++pos_;
        *out = JsonValue(std::move(arr));
        return true;
      }
      if (input_[pos_] != ',') {
        return Fail("expected ',' or ']' in array");
      }
      ++pos_;
    }
    return Fail("unterminated array");
  }

  static void AppendUtf8(std::string* out, uint32_t cp) {
    if (cp <= 0x7F) {
      out->push_back(static_cast<char>(cp));
    } else if (cp <= 0x7FF) {
      out->push_back(static_cast<char>(0xC0 | ((cp >> 6) & 0x1F)));
      out->push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp <= 0xFFFF) {
      out->push_back(static_cast<char>(0xE0 | ((cp >> 12) & 0x0F)));
      out->push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
      out->push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp <= 0x10FFFF) {
      out->push_back(static_cast<char>(0xF0 | ((cp >> 18) & 0x07)));
      out->push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
      out->push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
      out->push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    }
  }

  bool ParseHex4(uint32_t* out) {
    if (pos_ + 4 > input_.size()) {
      return Fail("truncated unicode escape");
    }
    uint32_t val = 0;
    for (int i = 0; i < 4; ++i) {
      char c = input_[pos_++];
      val <<= 4;
      if (c >= '0' && c <= '9') {
        val |= static_cast<uint32_t>(c - '0');
      } else if (c >= 'a' && c <= 'f') {
        val |= static_cast<uint32_t>(10 + (c - 'a'));
      } else if (c >= 'A' && c <= 'F') {
        val |= static_cast<uint32_t>(10 + (c - 'A'));
      } else {
        return Fail("invalid hex digit in unicode escape");
      }
    }
    *out = val;
    return true;
  }

  bool ParseString(std::string* out) {
    ++pos_;  // opening '"'
    out->clear();
    while (pos_ < input_.size()) {
      unsigned char c = static_cast<unsigned char>(input_[pos_++]);
      if (c == '"') {
        return true;
      }
      if (c < 0x20) {
        return Fail("unescaped control character in string");
      }
      if (c != '\\') {
        out->push_back(static_cast<char>(c));
        continue;
      }
      if (pos_ >= input_.size()) {
        return Fail("unterminated escape sequence");
      }
      char esc = input_[pos_++];
      switch (esc) {
        case '"':
          out->push_back('"');
          break;
        case '\\':
          out->push_back('\\');
          break;
        case '/':
          out->push_back('/');
          break;
        case 'b':
          out->push_back('\b');
          break;
        case 'f':
          out->push_back('\f');
          break;
        case 'n':
          out->push_back('\n');
          break;
        case 'r':
          out->push_back('\r');
          break;
        case 't':
          out->push_back('\t');
          break;
        case 'u': {
          uint32_t cp = 0;
          if (!ParseHex4(&cp)) {
            return false;
          }
          if (cp >= 0xD800 && cp <= 0xDBFF) {
            if (pos_ + 2 <= input_.size() && input_[pos_] == '\\' &&
                input_[pos_ + 1] == 'u') {
              pos_ += 2;
              uint32_t low = 0;
              if (!ParseHex4(&low)) {
                return false;
              }
              if (low >= 0xDC00 && low <= 0xDFFF) {
                cp = 0x10000 + (((cp - 0xD800) << 10) | (low - 0xDC00));
              }
            }
          }
          AppendUtf8(out, cp);
          break;
        }
        default:
          return Fail("invalid escape character");
      }
    }
    return Fail("unterminated string");
  }

  bool ParseNumber(JsonValue* out) {
    const std::size_t start = pos_;
    if (input_[pos_] == '-') {
      ++pos_;
    }
    if (pos_ >= input_.size()) {
      return Fail("invalid number");
    }
    if (input_[pos_] == '0') {
      ++pos_;
    } else if (input_[pos_] >= '1' && input_[pos_] <= '9') {
      while (pos_ < input_.size() && input_[pos_] >= '0' &&
             input_[pos_] <= '9') {
        ++pos_;
      }
    } else {
      return Fail("invalid number");
    }
    if (pos_ < input_.size() && input_[pos_] == '.') {
      ++pos_;
      if (pos_ >= input_.size() || input_[pos_] < '0' || input_[pos_] > '9') {
        return Fail("invalid fractional number");
      }
      while (pos_ < input_.size() && input_[pos_] >= '0' &&
             input_[pos_] <= '9') {
        ++pos_;
      }
    }
    if (pos_ < input_.size() && (input_[pos_] == 'e' || input_[pos_] == 'E')) {
      ++pos_;
      if (pos_ < input_.size() &&
          (input_[pos_] == '+' || input_[pos_] == '-')) {
        ++pos_;
      }
      if (pos_ >= input_.size() || input_[pos_] < '0' || input_[pos_] > '9') {
        return Fail("invalid exponent");
      }
      while (pos_ < input_.size() && input_[pos_] >= '0' &&
             input_[pos_] <= '9') {
        ++pos_;
      }
    }
    std::string token(input_.substr(start, pos_ - start));
    char* end_ptr = nullptr;
    double value = std::strtod(token.c_str(), &end_ptr);
    if (end_ptr == token.c_str() || !std::isfinite(value)) {
      return Fail("number out of range");
    }
    *out = JsonValue(value);
    return true;
  }

  std::string_view input_;
  std::size_t pos_ = 0;
  std::string error_;
};

std::vector<GpuEntry> ParseGpuList(const std::string& vendor_key,
                                   const JsonValue& arr_val) {
  std::vector<GpuEntry> list;
  if (!arr_val.IsArray()) {
    return list;
  }
  for (const JsonValue& item : arr_val.AsArray()) {
    GpuEntry entry;
    entry.vendor_key = vendor_key;
    entry.webgpu_vendor = vendor_key;
    entry.max_texture_size = 16384;
    if (item.IsString()) {
      entry.model = item.AsString();
      entry.webgpu_arch = InferWebGpuArch(vendor_key, entry.model);
      list.push_back(std::move(entry));
    } else if (item.IsArray() && !item.AsArray().empty()) {
      const auto& parts = item.AsArray();
      if (parts[0].IsString()) {
        entry.model = parts[0].AsString();
      }
      if (parts.size() >= 2 && parts[1].IsString()) {
        entry.device_id = parts[1].AsString();
      }
      if (parts.size() >= 3 && parts[2].IsString()) {
        entry.webgpu_arch = parts[2].AsString();
      } else {
        entry.webgpu_arch = InferWebGpuArch(vendor_key, entry.model);
      }
      if (!entry.model.empty()) {
        list.push_back(std::move(entry));
      }
    } else if (item.IsObject()) {
      if (const JsonValue* m = item.Find("model"); m && m->IsString()) {
        entry.model = m->AsString();
      }
      if (const JsonValue* d = item.Find("device_id"); d && d->IsString()) {
        entry.device_id = d->AsString();
      }
      if (const JsonValue* wg = item.Find("webgpu"); wg && wg->IsObject()) {
        if (const JsonValue* v = wg->Find("vendor"); v && v->IsString()) {
          entry.webgpu_vendor = v->AsString();
        }
        if (const JsonValue* a = wg->Find("architecture"); a && a->IsString()) {
          entry.webgpu_arch = a->AsString();
        }
        if (const JsonValue* t = wg->Find("max_texture_2d");
            t && t->IsNumber() && t->AsInt() >= 4096) {
          entry.max_texture_size = static_cast<uint32_t>(t->AsInt());
        }
      }
      if (const JsonValue* v = item.Find("webgpu_vendor"); v && v->IsString()) {
        entry.webgpu_vendor = v->AsString();
      }
      if (const JsonValue* a = item.Find("webgpu_arch"); a && a->IsString()) {
        entry.webgpu_arch = a->AsString();
      }
      if (entry.webgpu_arch.empty()) {
        entry.webgpu_arch = InferWebGpuArch(vendor_key, entry.model);
      }
      if (const JsonValue* t = item.Find("max_texture_size");
          t && t->IsNumber() && t->AsInt() >= 4096) {
        entry.max_texture_size = static_cast<uint32_t>(t->AsInt());
      }
      if (!entry.model.empty()) {
        list.push_back(std::move(entry));
      }
    }
  }
  return list;
}

void ApplyPlatformJson(const JsonValue& p_val, PlatformTable* dst) {
  if (!p_val.IsObject() || dst == nullptr) {
    return;
  }
  if (const JsonValue* v = p_val.Find("major_version");
      v && v->IsNumber() && v->AsInt() > 0) {
    dst->major_version = v->AsInt();
  }
  if (const JsonValue* v = p_val.Find("user_agent");
      v && v->IsString() && !v->AsString().empty()) {
    dst->user_agent = v->AsString();
  }
  if (const JsonValue* v = p_val.Find("navigator_platform");
      v && v->IsString() && !v->AsString().empty()) {
    dst->navigator_platform = v->AsString();
  }
  if (const JsonValue* v = p_val.Find("platform_version");
      v && v->IsString() && !v->AsString().empty()) {
    dst->default_platform_version = v->AsString();
  }
  if (const JsonValue* v = p_val.Find("arch");
      v && v->IsString() && !v->AsString().empty()) {
    dst->default_arch = v->AsString();
  }
  if (const JsonValue* v = p_val.Find("screens");
      v && v->IsArray() && !v->AsArray().empty()) {
    std::vector<ScreenOption> parsed;
    for (const JsonValue& s : v->AsArray()) {
      if (s.IsArray() && s.AsArray().size() >= 2 && s.AsArray()[0].IsNumber() &&
          s.AsArray()[1].IsNumber()) {
        ScreenOption opt;
        opt.width = s.AsArray()[0].AsInt();
        opt.height = s.AsArray()[1].AsInt();
        if (s.AsArray().size() >= 3 && s.AsArray()[2].IsNumber()) {
          opt.dpr = s.AsArray()[2].AsNumber(1.0);
          opt.has_dpr = true;
        }
        if (opt.width >= 320 && opt.height >= 240) {
          parsed.push_back(opt);
        }
      }
    }
    if (!parsed.empty()) {
      dst->screens = std::move(parsed);
    }
  }
  if (const JsonValue* v = p_val.Find("taskbar_heights");
      v && v->IsArray() && !v->AsArray().empty()) {
    std::vector<int> parsed;
    for (const JsonValue& item : v->AsArray()) {
      if (item.IsNumber() && item.AsInt() >= 0) {
        parsed.push_back(item.AsInt());
      }
    }
    if (!parsed.empty()) {
      dst->taskbar_heights = std::move(parsed);
    }
  }
  if (const JsonValue* v = p_val.Find("dprs");
      v && v->IsArray() && !v->AsArray().empty()) {
    std::vector<double> parsed;
    for (const JsonValue& item : v->AsArray()) {
      if (item.IsNumber() && item.AsNumber() > 0.0) {
        parsed.push_back(item.AsNumber());
      }
    }
    if (!parsed.empty()) {
      dst->dprs = std::move(parsed);
    }
  }
  if (const JsonValue* v = p_val.Find("hardware_concurrency");
      v && v->IsArray() && !v->AsArray().empty()) {
    std::vector<int> parsed;
    for (const JsonValue& item : v->AsArray()) {
      if (item.IsNumber() && item.AsInt() > 0) {
        parsed.push_back(item.AsInt());
      }
    }
    if (!parsed.empty()) {
      dst->hardware_concurrency = std::move(parsed);
    }
  }
  if (const JsonValue* v = p_val.Find("device_memory");
      v && v->IsArray() && !v->AsArray().empty()) {
    std::vector<int> parsed;
    for (const JsonValue& item : v->AsArray()) {
      if (item.IsNumber() && item.AsInt() > 0) {
        parsed.push_back(item.AsInt());
      }
    }
    if (!parsed.empty()) {
      dst->device_memory = std::move(parsed);
    }
  }
  if (const JsonValue* gpus_val = p_val.Find("gpus");
      gpus_val && gpus_val->IsObject() && !gpus_val->AsObject().empty()) {
    std::map<std::string, std::vector<GpuEntry>> parsed_gpus;
    for (const auto& [vendor_key, list_val] : gpus_val->AsObject()) {
      auto entries = ParseGpuList(vendor_key, list_val);
      if (!entries.empty()) {
        parsed_gpus[vendor_key] = std::move(entries);
      }
    }
    if (!parsed_gpus.empty()) {
      dst->gpus = std::move(parsed_gpus);
    }
  }
  if (const JsonValue* weights_val = p_val.Find("gpu_vendor_weights");
      weights_val && weights_val->IsObject() &&
      !weights_val->AsObject().empty()) {
    std::map<std::string, double> parsed_weights;
    for (const auto& [vendor_key, w_val] : weights_val->AsObject()) {
      if (w_val.IsNumber() && w_val.AsNumber() > 0.0) {
        parsed_weights[vendor_key] = w_val.AsNumber();
      }
    }
    if (!parsed_weights.empty()) {
      dst->gpu_vendor_weights = std::move(parsed_weights);
    }
  }
  if (const JsonValue* fonts_val = p_val.Find("fonts");
      fonts_val && fonts_val->IsArray() && !fonts_val->AsArray().empty()) {
    std::vector<std::string> parsed;
    for (const JsonValue& item : fonts_val->AsArray()) {
      if (item.IsString() && !item.AsString().empty()) {
        parsed.push_back(item.AsString());
      }
    }
    if (!parsed.empty()) {
      dst->fonts = std::move(parsed);
    }
  }
  if (const JsonValue* voices_val = p_val.Find("voices");
      voices_val && voices_val->IsArray() && !voices_val->AsArray().empty()) {
    std::vector<SpeechVoice> parsed;
    for (const JsonValue& item : voices_val->AsArray()) {
      if (item.IsObject()) {
        SpeechVoice voice;
        if (const JsonValue* n = item.Find("name"); n && n->IsString()) {
          voice.name = n->AsString();
        }
        if (const JsonValue* l = item.Find("lang"); l && l->IsString()) {
          voice.lang = l->AsString();
        }
        if (const JsonValue* loc = item.Find("local"); loc && loc->IsBool()) {
          voice.local_service = loc->AsBool(true);
        }
        if (!voice.name.empty() && !voice.lang.empty()) {
          parsed.push_back(std::move(voice));
        }
      } else if (item.IsArray() && item.AsArray().size() >= 2 &&
                 item.AsArray()[0].IsString() && item.AsArray()[1].IsString()) {
        SpeechVoice voice;
        voice.name = item.AsArray()[0].AsString();
        voice.lang = item.AsArray()[1].AsString();
        if (item.AsArray().size() >= 3 && item.AsArray()[2].IsBool()) {
          voice.local_service = item.AsArray()[2].AsBool(true);
        }
        parsed.push_back(std::move(voice));
      }
    }
    if (!parsed.empty()) {
      dst->voices = std::move(parsed);
    }
  }
  if (const JsonValue* loc_val = p_val.Find("locale_profiles");
      loc_val && loc_val->IsArray() && !loc_val->AsArray().empty()) {
    std::vector<LocaleProfile> parsed;
    for (const JsonValue& item : loc_val->AsArray()) {
      if (!item.IsObject()) {
        continue;
      }
      LocaleProfile lp;
      if (const JsonValue* l = item.Find("locale"); l && l->IsString()) {
        lp.locale = l->AsString();
      }
      if (const JsonValue* tz = item.Find("timezone"); tz && tz->IsString()) {
        lp.timezone = tz->AsString();
      }
      if (const JsonValue* langs = item.Find("languages");
          langs && langs->IsArray()) {
        for (const JsonValue& lang : langs->AsArray()) {
          if (lang.IsString() && !lang.AsString().empty()) {
            lp.languages.push_back(lang.AsString());
          }
        }
      }
      if (!lp.locale.empty() && !lp.timezone.empty() && !lp.languages.empty()) {
        parsed.push_back(std::move(lp));
      }
    }
    if (!parsed.empty()) {
      dst->locale_profiles = std::move(parsed);
    }
  }
  if (const JsonValue* md_val = p_val.Find("media_devices");
      md_val && md_val->IsArray() && !md_val->AsArray().empty()) {
    std::vector<MediaDeviceTemplate> parsed;
    for (const JsonValue& item : md_val->AsArray()) {
      if (!item.IsObject()) {
        continue;
      }
      MediaDeviceTemplate dev;
      if (const JsonValue* k = item.Find("kind"); k && k->IsString()) {
        dev.kind = k->AsString();
      }
      if (const JsonValue* l = item.Find("label"); l && l->IsString()) {
        dev.label = l->AsString();
      }
      if (const JsonValue* w = item.Find("weight"); w && w->IsNumber()) {
        dev.weight = w->AsNumber(1.0);
      }
      if (!dev.kind.empty()) {
        parsed.push_back(std::move(dev));
      }
    }
    if (!parsed.empty()) {
      dst->media_devices = std::move(parsed);
    }
  }
  if (const JsonValue* tm_val = p_val.Find("textmetrics");
      tm_val && tm_val->IsObject()) {
    for (const auto& [family, spec] : tm_val->AsObject()) {
      TextMetricCalibration cal;
      cal.font_family = family;
      if (spec.IsNumber()) {
        cal.width_scale = spec.AsNumber(1.0);
      } else if (spec.IsObject()) {
        if (const JsonValue* ws = spec.Find("width_scale");
            ws && ws->IsNumber()) {
          cal.width_scale = ws->AsNumber(1.0);
        }
        if (const JsonValue* ad = spec.Find("ascent_delta");
            ad && ad->IsNumber()) {
          cal.ascent_delta = ad->AsNumber(0.0);
        }
        if (const JsonValue* dd = spec.Find("descent_delta");
            dd && dd->IsNumber()) {
          cal.descent_delta = dd->AsNumber(0.0);
        }
      }
      dst->textmetrics[PersonaTables::NormalizeLower(family)] = std::move(cal);
    }
  }
  if (const JsonValue* audio_val = p_val.Find("audio");
      audio_val && audio_val->IsObject()) {
    if (const JsonValue* g = audio_val->Find("gain_scale");
        g && g->IsNumber()) {
      dst->audio_calibration.gain_scale = g->AsNumber(1.0);
    }
    if (const JsonValue* d = audio_val->Find("dc_offset"); d && d->IsNumber()) {
      dst->audio_calibration.dc_offset = d->AsNumber(0.0);
    }
    if (const JsonValue* n = audio_val->Find("noise_amplitude");
        n && n->IsNumber() && n->AsNumber() >= 0.0) {
      dst->audio_calibration.noise_amplitude = n->AsNumber(1.0e-6);
    }
  }
  if (const JsonValue* canvas_val = p_val.Find("canvas");
      canvas_val && canvas_val->IsObject()) {
    if (const JsonValue* p = canvas_val->Find("noise_probability");
        p && p->IsNumber() && p->AsNumber() >= 0.0 && p->AsNumber() <= 1.0) {
      dst->canvas_calibration.noise_probability = p->AsNumber(0.05);
    }
    if (const JsonValue* m = canvas_val->Find("max_channel_delta");
        m && m->IsNumber() && m->AsInt() >= 0 && m->AsInt() <= 4) {
      dst->canvas_calibration.max_channel_delta = m->AsInt(1);
    }
  }
}

PlatformTable MakeWindowsDefault() {
  PlatformTable t;
  t.major_version = 159;
  t.user_agent =
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36";
  t.navigator_platform = "Win32";
  t.default_platform_version = "15.0.0";
  t.default_arch = "x86";
  t.default_bitness = "64";
  t.screens = {{1920, 1080, 1.0, false}, {1920, 1200, 1.0, false},
               {2560, 1440, 1.0, false}, {3440, 1440, 1.0, false},
               {1600, 900, 1.0, false},  {1366, 768, 1.0, false}};
  t.taskbar_heights = {48};
  t.dprs = {1.0};
  t.hardware_concurrency = {4, 8, 12, 16, 20};
  t.device_memory = {4, 8, 16, 32};
  t.gpus["intel"] = {
      {"intel", "Intel(R) UHD Graphics 630", "0x00003E9B", "intel", "gen-9",
       16384},
      {"intel", "Intel(R) UHD Graphics 620", "0x00005917", "intel", "gen-9",
       16384},
      {"intel", "Intel(R) Iris(R) Xe Graphics", "0x00009A49", "intel",
       "gen-12lp", 16384},
      {"intel", "Intel(R) Arc(TM) Graphics", "0x00007D55", "intel", "xe-lpg",
       16384},
  };
  t.gpus["nvidia"] = {
      {"nvidia", "NVIDIA GeForce RTX 3060", "0x00002504", "nvidia", "ampere",
       16384},
      {"nvidia", "NVIDIA GeForce RTX 3080", "0x0000220A", "nvidia", "ampere",
       16384},
      {"nvidia", "NVIDIA GeForce GTX 1660 SUPER", "0x000021C4", "nvidia",
       "turing", 16384},
      {"nvidia", "NVIDIA GeForce RTX 4070", "0x00002786", "nvidia", "ada",
       16384},
  };
  t.gpus["amd"] = {
      {"amd", "AMD Radeon RX 6700 XT", "0x000073DF", "amd", "rdna-2", 16384},
      {"amd", "AMD Radeon RX 7800 XT", "0x0000747E", "amd", "rdna-3", 16384},
  };
  t.gpu_vendor_weights = {{"intel", 0.56}, {"nvidia", 0.34}, {"amd", 0.10}};
  t.fonts = {
      "Arial", "Arial Black", "Arial Narrow", "Bahnschrift", "Calibri",
      "Calibri Light", "Cambria", "Cambria Math", "Candara", "Comic Sans MS",
      "Consolas", "Constantia", "Corbel", "Courier New", "Ebrima",
      "Franklin Gothic Medium", "Gabriola", "Gadugi", "Georgia", "Impact",
      "Ink Free", "Javanese Text", "Leelawadee UI", "Lucida Console",
      "Marlett", "Microsoft Sans Serif", "Mongolian Baiti", "MS Gothic",
      "MS UI Gothic", "MV Boli", "Myanmar Text", "Nirmala UI",
      "Palatino Linotype", "Segoe UI", "Segoe UI Emoji", "Segoe UI Historic",
      "Segoe UI Symbol", "Sitka", "Sylfaen", "Symbol", "Tahoma",
      "Times New Roman", "Trebuchet MS", "Verdana", "Webdings", "Wingdings",
  };
  t.voices = {
      {"Microsoft David - English (United States)", "en-US", true},
      {"Microsoft Mark - English (United States)", "en-US", true},
      {"Microsoft Zira - English (United States)", "en-US", true},
      {"Microsoft Hazel - English (United Kingdom)", "en-GB", true},
      {"Microsoft Julie - French (France)", "fr-FR", true},
      {"Microsoft Stefan - German (Germany)", "de-DE", true},
      {"Microsoft Haruka - Japanese (Japan)", "ja-JP", true},
  };
  t.media_devices = {
      {"audioinput", "Microphone Array (Realtek(R) Audio)", 1.0},
      {"audiooutput", "Speakers (Realtek(R) Audio)", 1.0},
      {"videoinput", "Integrated Webcam", 1.0},
  };
  t.locale_profiles = {
      {"en-US", "America/Los_Angeles", {"en-US", "en"}},
      {"en-US", "America/New_York", {"en-US", "en"}},
      {"en-GB", "Europe/London", {"en-GB", "en"}},
      {"de-DE", "Europe/Berlin", {"de-DE", "de", "en"}},
  };
  t.textmetrics["arial"] = {"Arial", 1.000, 0.0, 0.0};
  t.textmetrics["calibri"] = {"Calibri", 0.996, 0.0, 0.0};
  t.textmetrics["segoe ui"] = {"Segoe UI", 1.004, 0.0, 0.0};
  t.textmetrics["consolas"] = {"Consolas", 1.000, 0.0, 0.0};
  t.textmetrics["times new roman"] = {"Times New Roman", 1.000, 0.0, 0.0};
  t.textmetrics["georgia"] = {"Georgia", 1.002, 0.0, 0.0};
  t.audio_calibration = {0.9999985, 0.0, 8.0e-7};
  t.canvas_calibration = {0.05, 1};
  return t;
}

PlatformTable MakeMacOsDefault() {
  PlatformTable t;
  t.major_version = 159;
  t.user_agent =
      "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36";
  t.navigator_platform = "MacIntel";
  t.default_platform_version = "14.6.1";
  t.default_arch = "arm";
  t.default_bitness = "64";
  t.screens = {{1440, 900, 2.0, true},  {1512, 982, 2.0, true},
               {1728, 1117, 2.0, true}, {2560, 1440, 1.0, true},
               {2560, 1600, 2.0, true}};
  t.taskbar_heights = {30};
  t.dprs = {2.0};
  t.hardware_concurrency = {8, 10, 12, 18};
  t.device_memory = {8, 16, 32};
  t.gpus["apple"] = {
      {"apple", "M1 Pro", "", "apple", "common-2", 16384},
      {"apple", "M1 Max", "", "apple", "common-2", 16384},
      {"apple", "M2", "", "apple", "common-2", 16384},
      {"apple", "M2 Pro", "", "apple", "common-2", 16384},
      {"apple", "M3", "", "apple", "common-3", 16384},
      {"apple", "M3 Pro", "", "apple", "common-3", 16384},
      {"apple", "M4", "", "apple", "common-3", 16384},
      {"apple", "M5", "", "apple", "common-3", 16384},
  };
  t.gpu_vendor_weights = {{"apple", 1.0}};
  t.fonts = {
      "American Typewriter", "Andale Mono", "Apple Chancery",
      "Apple Color Emoji", "Apple SD Gothic Neo", "Arial", "Arial Black",
      "Arial Hebrew", "Arial Narrow", "Avenir", "Avenir Next",
      "Brush Script MT", "Chalkboard", "Comic Sans MS", "Copperplate",
      "Courier", "Courier New", "Didot", "Futura", "Geneva", "Georgia",
      "Helvetica", "Helvetica Neue", "Herculanum", "Impact", "Lucida Grande",
      "Menlo", "Monaco", "Optima", "Palatino", "Papyrus", "SF Pro Display",
      "SF Pro Text", "SF Mono", "Tahoma", "Times", "Times New Roman",
      "Trebuchet MS", "Verdana",
  };
  t.voices = {
      {"Samantha", "en-US", true},
      {"Albert", "en-US", true},
      {"Alice", "it-IT", true},
      {"Alva", "sv-SE", true},
      {"Amélie", "fr-CA", true},
      {"Daniel", "en-GB", true},
      {"Kyoko", "ja-JP", true},
  };
  t.media_devices = {
      {"audioinput", "MacBook Pro Microphone", 1.0},
      {"audiooutput", "MacBook Pro Speakers", 1.0},
      {"videoinput", "FaceTime HD Camera", 1.0},
  };
  t.locale_profiles = {
      {"en-US", "America/Los_Angeles", {"en-US", "en"}},
      {"en-US", "America/New_York", {"en-US", "en"}},
      {"en-GB", "Europe/London", {"en-GB", "en"}},
      {"de-DE", "Europe/Berlin", {"de-DE", "de", "en"}},
  };
  t.textmetrics["helvetica"] = {"Helvetica", 1.000, 0.0, 0.0};
  t.textmetrics["helvetica neue"] = {"Helvetica Neue", 1.002, 0.0, 0.0};
  t.textmetrics["sf pro text"] = {"SF Pro Text", 0.998, 0.0, 0.0};
  t.textmetrics["menlo"] = {"Menlo", 1.000, 0.0, 0.0};
  t.textmetrics["arial"] = {"Arial", 0.999, 0.0, 0.0};
  t.audio_calibration = {0.9999992, 0.0, 6.0e-7};
  t.canvas_calibration = {0.05, 1};
  return t;
}

PlatformTable MakeLinuxDefault() {
  PlatformTable t;
  t.major_version = 159;
  t.user_agent =
      "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36";
  t.navigator_platform = "Linux x86_64";
  t.default_platform_version = "6.8.0";
  t.default_arch = "x86";
  t.default_bitness = "64";
  t.screens = {{1920, 1080, 1.0, false}, {2560, 1440, 1.0, false},
               {3840, 2160, 1.0, false}, {1600, 900, 1.0, false}};
  t.taskbar_heights = {0};
  t.dprs = {1.0};
  t.hardware_concurrency = {4, 8, 12, 16};
  t.device_memory = {4, 8, 16};
  t.gpus["intel"] = {
      {"intel", "Intel(R) UHD Graphics 630", "0x00003E9B", "intel", "gen-9",
       16384},
      {"intel", "Intel(R) Iris(R) Xe Graphics", "0x00009A49", "intel",
       "gen-12lp", 16384},
  };
  t.gpus["nvidia"] = {
      {"nvidia", "NVIDIA GeForce RTX 3060", "0x00002504", "nvidia", "ampere",
       16384},
      {"nvidia", "NVIDIA GeForce GTX 1660 SUPER", "0x000021C4", "nvidia",
       "turing", 16384},
  };
  t.gpus["amd"] = {
      {"amd", "AMD Radeon RX 6700 XT", "0x000073DF", "amd", "rdna-2", 16384},
  };
  t.gpu_vendor_weights = {{"intel", 0.45}, {"nvidia", 0.40}, {"amd", 0.15}};
  t.fonts = {
      "DejaVu Sans", "DejaVu Sans Mono", "DejaVu Serif", "Liberation Sans",
      "Liberation Mono", "Liberation Serif", "Noto Color Emoji", "Noto Sans",
      "Noto Sans Mono", "Ubuntu", "Ubuntu Mono",
  };
  t.voices = {
      {"English (America)", "en-US", true},
      {"English (Britain)", "en-GB", true},
  };
  t.media_devices = {
      {"audioinput", "Built-in Audio Analog Stereo", 1.0},
      {"audiooutput", "Built-in Audio Analog Stereo", 1.0},
      {"videoinput", "Integrated Camera", 1.0},
  };
  t.locale_profiles = {
      {"en-US", "America/Los_Angeles", {"en-US", "en"}},
      {"en-GB", "Europe/London", {"en-GB", "en"}},
  };
  t.textmetrics["dejavu sans"] = {"DejaVu Sans", 1.000, 0.0, 0.0};
  t.textmetrics["liberation sans"] = {"Liberation Sans", 1.000, 0.0, 0.0};
  t.audio_calibration = {1.0, 0.0, 7.0e-7};
  t.canvas_calibration = {0.05, 1};
  return t;
}

}  // namespace

const JsonValue* JsonValue::Find(const std::string& key) const {
  if (!IsObject()) {
    return nullptr;
  }
  auto it = obj_val_.find(key);
  return it == obj_val_.end() ? nullptr : &it->second;
}

bool ParseJson(std::string_view input, JsonValue* out, std::string* error) {
  if (out == nullptr) {
    if (error != nullptr) {
      *error = "null output pointer";
    }
    return false;
  }
  JsonParser parser(input);
  return parser.Parse(out, error);
}

std::string PersonaTables::NormalizeLower(std::string_view input) {
  std::string out;
  out.reserve(input.size());
  for (unsigned char c : input) {
    out.push_back(static_cast<char>(std::tolower(c)));
  }
  return out;
}

PersonaTables::PersonaTables() {
  platforms_["windows"] = MakeWindowsDefault();
  platforms_["macos"] = MakeMacOsDefault();
  platforms_["linux"] = MakeLinuxDefault();
}

PersonaTables PersonaTables::BuiltinDefaults() { return PersonaTables(); }

bool PersonaTables::LoadFromJsonString(std::string_view json_text,
                                       PersonaTables* out,
                                       std::string* error) {
  if (out == nullptr) {
    if (error != nullptr) {
      *error = "null output pointer";
    }
    return false;
  }
  JsonValue root;
  if (!ParseJson(json_text, &root, error)) {
    return false;
  }
  if (!root.IsObject()) {
    if (error != nullptr) {
      *error = "persona dataset root must be a JSON object";
    }
    return false;
  }

  PersonaTables tables = BuiltinDefaults();
  if (const JsonValue* sv = root.Find("schema_version"); sv && sv->IsNumber()) {
    tables.schema_version_ = sv->AsInt(1);
    if (tables.schema_version_ != 1 && tables.schema_version_ != 2) {
      if (error != nullptr) {
        *error = "unsupported persona dataset schema_version";
      }
      return false;
    }
  }

  bool recognized = false;
  // Format A: open-personas.json v1/v2 ("platforms": { "windows": ...,
  // "macos": ..., "linux": ... })
  if (const JsonValue* platforms = root.Find("platforms");
      platforms && platforms->IsObject()) {
    recognized = true;
    for (const auto& [name, p_val] : platforms->AsObject()) {
      std::string key = NormalizeLower(name);
      auto it = tables.platforms_.find(key);
      if (it == tables.platforms_.end()) {
        PlatformTable custom = MakeLinuxDefault();
        ApplyPlatformJson(p_val, &custom);
        tables.platforms_[key] = std::move(custom);
      } else {
        ApplyPlatformJson(p_val, &it->second);
      }
    }
  }

  // Format B: open-personas.json v2 rich "tables" sections (gpus with WebGPU
  // metadata, media_devices, canvas, audio, client_hints).
  if (const JsonValue* tbls = root.Find("tables"); tbls && tbls->IsObject()) {
    recognized = true;
    if (const JsonValue* gpus = tbls->Find("gpus"); gpus && gpus->IsObject()) {
      for (const auto& [vk, list_val] : gpus->AsObject()) {
        auto entries = ParseGpuList(vk, list_val);
        if (entries.empty()) {
          continue;
        }
        if (vk == "apple") {
          tables.platforms_["macos"].gpus["apple"] = std::move(entries);
        } else {
          tables.platforms_["windows"].gpus[vk] = entries;
          tables.platforms_["linux"].gpus[vk] = std::move(entries);
        }
      }
    }
    if (const JsonValue* md = tbls->Find("media_devices");
        md && md->IsObject()) {
      for (const auto& [pname, pmd] : md->AsObject()) {
        auto it = tables.platforms_.find(NormalizeLower(pname));
        if (it == tables.platforms_.end() || !pmd.IsObject()) {
          continue;
        }
        std::vector<MediaDeviceTemplate> parsed;
        for (const char* kind : {"audioinput", "audiooutput", "videoinput"}) {
          if (const JsonValue* arr = pmd.Find(kind);
              arr && arr->IsArray() && !arr->AsArray().empty()) {
            const JsonValue& first = arr->AsArray()[0];
            if (first.IsObject()) {
              MediaDeviceTemplate dev;
              dev.kind = kind;
              if (const JsonValue* lbl = first.Find("label");
                  lbl && lbl->IsString()) {
                dev.label = lbl->AsString();
              }
              if (const JsonValue* w = first.Find("weight");
                  w && w->IsNumber()) {
                dev.weight = w->AsNumber(1.0);
              }
              if (!dev.label.empty()) {
                parsed.push_back(std::move(dev));
              }
            }
          }
        }
        if (!parsed.empty()) {
          it->second.media_devices = std::move(parsed);
        }
      }
    }
    if (const JsonValue* audio = tbls->Find("audio");
        audio && audio->IsObject()) {
      for (const auto& [pname, pa] : audio->AsObject()) {
        auto it = tables.platforms_.find(NormalizeLower(pname));
        if (it == tables.platforms_.end() || !pa.IsObject()) {
          continue;
        }
        if (const JsonValue* amp = pa.Find("delta_amplitude");
            amp && amp->IsNumber() && amp->AsNumber() >= 0.0) {
          it->second.audio_calibration.noise_amplitude = amp->AsNumber();
        }
      }
    }
    if (const JsonValue* canvas = tbls->Find("canvas");
        canvas && canvas->IsObject()) {
      for (const auto& [pname, pc] : canvas->AsObject()) {
        auto it = tables.platforms_.find(NormalizeLower(pname));
        if (it == tables.platforms_.end() || !pc.IsObject()) {
          continue;
        }
        if (const JsonValue* amp = pc.Find("noise_amplitude");
            amp && amp->IsNumber() && amp->AsInt() >= 0 && amp->AsInt() <= 4) {
          it->second.canvas_calibration.max_channel_delta = amp->AsInt(1);
        }
      }
    }
    if (const JsonValue* ch = tbls->Find("client_hints");
        ch && ch->IsObject()) {
      for (const auto& [pname, pch] : ch->AsObject()) {
        auto it = tables.platforms_.find(NormalizeLower(pname));
        if (it == tables.platforms_.end() || !pch.IsObject()) {
          continue;
        }
        if (const JsonValue* arch = pch.Find("architecture");
            arch && arch->IsString() && !arch->AsString().empty()) {
          it->second.default_arch = arch->AsString();
        }
        if (const JsonValue* bits = pch.Find("bitness");
            bits && bits->IsString() && !bits->AsString().empty()) {
          it->second.default_bitness = bits->AsString();
        }
      }
    }
  }

  // Format C: extended top-level table overrides (apple/intel/nvidia/amd/etc.)
  if (const JsonValue* apple = root.Find("apple"); apple && apple->IsArray()) {
    auto entries = ParseGpuList("apple", *apple);
    if (!entries.empty()) {
      tables.platforms_["macos"].gpus["apple"] = std::move(entries);
      recognized = true;
    }
  }
  if (const JsonValue* intel = root.Find("intel"); intel && intel->IsArray()) {
    auto entries = ParseGpuList("intel", *intel);
    if (!entries.empty()) {
      tables.platforms_["windows"].gpus["intel"] = entries;
      tables.platforms_["linux"].gpus["intel"] = std::move(entries);
      recognized = true;
    }
  }
  if (const JsonValue* nvidia = root.Find("nvidia");
      nvidia && nvidia->IsArray()) {
    auto entries = ParseGpuList("nvidia", *nvidia);
    if (!entries.empty()) {
      tables.platforms_["windows"].gpus["nvidia"] = entries;
      tables.platforms_["linux"].gpus["nvidia"] = std::move(entries);
      recognized = true;
    }
  }
  if (const JsonValue* amd = root.Find("amd"); amd && amd->IsArray()) {
    auto entries = ParseGpuList("amd", *amd);
    if (!entries.empty()) {
      tables.platforms_["windows"].gpus["amd"] = entries;
      tables.platforms_["linux"].gpus["amd"] = std::move(entries);
      recognized = true;
    }
  }

  if (!recognized) {
    if (error != nullptr) {
      *error = "persona dataset contains no recognized platform or GPU tables";
    }
    return false;
  }

  tables.loaded_from_external_ = true;
  *out = std::move(tables);
  return true;
}

bool PersonaTables::LoadFromFile(const std::string& path,
                                 PersonaTables* out,
                                 std::string* error) {
  std::ifstream file(path, std::ios::in | std::ios::binary);
  if (!file.is_open()) {
    if (error != nullptr) {
      *error = "failed to open persona table file: " + path;
    }
    return false;
  }
  std::ostringstream buffer;
  buffer << file.rdbuf();
  return LoadFromJsonString(buffer.str(), out, error);
}

bool PersonaTables::HasPlatform(std::string_view platform) const {
  return platforms_.find(NormalizeLower(platform)) != platforms_.end();
}

const PlatformTable& PersonaTables::GetPlatform(
    std::string_view platform) const {
  auto it = platforms_.find(NormalizeLower(platform));
  if (it != platforms_.end()) {
    return it->second;
  }
  return platforms_.at("windows");
}

}  // namespace cloakbrowser
