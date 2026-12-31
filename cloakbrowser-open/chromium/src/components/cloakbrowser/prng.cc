// Copyright 2026 CloakBrowser Open Contributors
// SPDX-License-Identifier: MIT

#include "prng.h"

#include <cmath>
#include <limits>

namespace cloakbrowser {

namespace {

constexpr uint64_t kFnvOffsetBasis = 14695981039346656037ULL;
constexpr uint64_t kFnvPrime = 1099511628211ULL;
constexpr uint64_t kSplitMixIncrement = 0x9E3779B97F4A7C15ULL;

uint64_t FnvUpdate(uint64_t hash, const uint8_t* bytes, std::size_t len) {
  for (std::size_t i = 0; i < len; ++i) {
    hash ^= static_cast<uint64_t>(bytes[i]);
    hash *= kFnvPrime;
  }
  return hash;
}

uint64_t FnvUpdateLengthPrefixed(uint64_t hash, std::string_view field) {
  uint64_t len = static_cast<uint64_t>(field.size());
  uint8_t le[8];
  for (int i = 0; i < 8; ++i) {
    le[i] = static_cast<uint8_t>((len >> (i * 8)) & 0xFFU);
  }
  hash = FnvUpdate(hash, le, sizeof(le));
  if (!field.empty()) {
    hash = FnvUpdate(hash, reinterpret_cast<const uint8_t*>(field.data()),
                     field.size());
  }
  return hash;
}

}  // namespace

uint64_t Mix64(uint64_t x) {
  x ^= x >> 30;
  x *= 0xBF58476D1CE4E5B9ULL;
  x ^= x >> 27;
  x *= 0x94D049BB133111EBULL;
  x ^= x >> 31;
  return x;
}

uint64_t HashBytes(const void* data, std::size_t length, uint64_t salt) {
  uint64_t h = kFnvOffsetBasis ^ Mix64(salt);
  if (data != nullptr && length > 0) {
    h = FnvUpdate(h, static_cast<const uint8_t*>(data), length);
  }
  return Mix64(h ^ (static_cast<uint64_t>(length) * kSplitMixIncrement));
}

uint64_t HashString(std::string_view text, uint64_t salt) {
  return HashBytes(text.data(), text.size(), salt);
}

uint64_t DeriveDomainSeed(std::string_view seed,
                          std::string_view platform,
                          std::string_view domain) {
  uint64_t h1 = kFnvOffsetBasis;
  h1 = FnvUpdateLengthPrefixed(h1, "cloakbrowser-open-prng-v1");
  h1 = FnvUpdateLengthPrefixed(h1, platform);
  h1 = FnvUpdateLengthPrefixed(h1, seed);
  h1 = FnvUpdateLengthPrefixed(h1, domain);

  // Secondary cross-mixed accumulator so adjacent seeds/domains diverge with
  // full 64-bit avalanche.
  uint64_t h2 = kFnvOffsetBasis ^ 0xA0761D6478BD642FULL;
  h2 = FnvUpdateLengthPrefixed(h2, domain);
  h2 = FnvUpdateLengthPrefixed(h2, seed);
  h2 = FnvUpdateLengthPrefixed(h2, platform);

  return Mix64(h1 ^ Mix64(h2 + kSplitMixIncrement));
}

SeededPrng::SeededPrng(uint64_t initial_state)
    : state_(Mix64(initial_state + kSplitMixIncrement)) {}

SeededPrng::SeededPrng(std::string_view seed,
                       std::string_view platform,
                       std::string_view domain)
    : state_(DeriveDomainSeed(seed, platform, domain)) {}

uint64_t SeededPrng::NextUint64() {
  state_ += kSplitMixIncrement;
  return Mix64(state_);
}

double SeededPrng::NextDouble() {
  // Top 53 bits divided by 2^53 yields exact uniform spacing in [0.0, 1.0).
  constexpr double kScale = 1.0 / 9007199254740992.0;
  return static_cast<double>(NextUint64() >> 11) * kScale;
}

int64_t SeededPrng::RangeInt(int64_t lo, int64_t hi) {
  if (lo >= hi) {
    return lo;
  }
  const uint64_t span =
      static_cast<uint64_t>(hi) - static_cast<uint64_t>(lo);
  if (span == std::numeric_limits<uint64_t>::max()) {
    return static_cast<int64_t>(NextUint64());
  }
  const uint64_t bound = span + 1;
  // Unbiased Lemire/rejection threshold.
  const uint64_t threshold = (0ULL - bound) % bound;
  while (true) {
    const uint64_t r = NextUint64();
    if (r >= threshold) {
      return static_cast<int64_t>(static_cast<uint64_t>(lo) + (r % bound));
    }
  }
}

double SeededPrng::RangeDouble(double lo, double hi) {
  if (lo >= hi) {
    return lo;
  }
  return lo + NextDouble() * (hi - lo);
}

std::size_t SeededPrng::PickWeighted(const std::vector<double>& weights) {
  if (weights.empty()) {
    return 0;
  }
  double total = 0.0;
  for (double w : weights) {
    if (std::isfinite(w) && w > 0.0) {
      total += w;
    }
  }
  if (total <= 0.0) {
    return 0;
  }
  const double target = NextDouble() * total;
  double acc = 0.0;
  std::size_t last_positive = 0;
  for (std::size_t i = 0; i < weights.size(); ++i) {
    const double w = weights[i];
    if (!std::isfinite(w) || w <= 0.0) {
      continue;
    }
    last_positive = i;
    acc += w;
    if (target < acc) {
      return i;
    }
  }
  return last_positive;
}

}  // namespace cloakbrowser
