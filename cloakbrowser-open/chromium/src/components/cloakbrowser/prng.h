// Copyright 2026 CloakBrowser Open Contributors
// SPDX-License-Identifier: MIT

#ifndef COMPONENTS_CLOAKBROWSER_PRNG_H_
#define COMPONENTS_CLOAKBROWSER_PRNG_H_

#include <cstddef>
#include <cstdint>
#include <string_view>
#include <utility>
#include <vector>

#include "switches.h"

namespace cloakbrowser {

// SplitMix64 avalanche finalizer.
CLOAKBROWSER_EXPORT uint64_t Mix64(uint64_t x);

// Deterministic 64-bit FNV-1a + SplitMix64 hash over raw bytes.
CLOAKBROWSER_EXPORT uint64_t HashBytes(const void* data,
                                       std::size_t length,
                                       uint64_t salt = 0x9E3779B97F4A7C15ULL);

CLOAKBROWSER_EXPORT uint64_t HashString(std::string_view text,
                                        uint64_t salt = 0x9E3779B97F4A7C15ULL);

// Domain-separated 64-bit seed derivation for (seed, platform, domain).
CLOAKBROWSER_EXPORT uint64_t DeriveDomainSeed(std::string_view seed,
                                              std::string_view platform,
                                              std::string_view domain);

// Clean-room deterministic SplitMix64 PRNG with domain separation.
class CLOAKBROWSER_EXPORT SeededPrng {
 public:
  explicit SeededPrng(uint64_t initial_state);
  SeededPrng(std::string_view seed,
             std::string_view platform,
             std::string_view domain);

  // Advances state and returns a uniformly distributed 64-bit unsigned integer.
  uint64_t NextUint64();

  // Returns a uniformly distributed 53-bit precision double in [0.0, 1.0).
  double NextDouble();

  // Returns a uniformly distributed integer in the inclusive range [lo, hi].
  // If lo >= hi, returns lo.
  int64_t RangeInt(int64_t lo, int64_t hi);

  // Returns a uniformly distributed double in [lo, hi).
  // If lo >= hi, returns lo.
  double RangeDouble(double lo, double hi);

  // Selects an index in [0, weights.size()) proportional to positive weights.
  // Returns 0 if |weights| is empty or all weights are <= 0.
  std::size_t PickWeighted(const std::vector<double>& weights);

  template <typename T>
  const T& PickWeighted(const std::vector<std::pair<T, double>>& items) {
    std::vector<double> weights;
    weights.reserve(items.size());
    for (const auto& entry : items) {
      weights.push_back(entry.second);
    }
    return items[PickWeighted(weights)].first;
  }

  template <typename T>
  const T& Pick(const std::vector<T>& items) {
    const std::size_t idx = static_cast<std::size_t>(
        RangeInt(0, static_cast<int64_t>(items.size() - 1)));
    return items[idx];
  }

 private:
  uint64_t state_;
};

}  // namespace cloakbrowser

#endif  // COMPONENTS_CLOAKBROWSER_PRNG_H_
