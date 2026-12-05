// `gnu_order::string_set` against the table it claims to be.
//
// Built with GCC, so `std::unordered_set<std::string>` here is libstdc++'s.
// The same random operations go through both: inserts, repeats, erasures by
// iterator, copies and moves, the things rdchiral_cpp does to its outcome
// set. After every one the two must iterate in the same order.
//
// usage: gnu_order_test [rounds]
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <unordered_set>
#include <vector>

#include "gnu_order.hpp"

#ifndef __GLIBCXX__
#error "this test means nothing unless the standard library is libstdc++"
#endif

namespace {

// A small generator with a fixed seed: the run is the same every time.
struct Rng {
    std::uint64_t state;
    std::uint64_t next() {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        return state;
    }
    std::size_t below(std::size_t n) { return static_cast<std::size_t>(next() % n); }
};

std::string word(Rng& rng) {
    // Lengths either side of eight, sixteen and twenty-four bytes: the hash
    // reads whole words and then a tail.
    static const char alphabet[] = "CNOPSclnos()[]=#@+-/\\123456.H";
    const std::size_t length = 1 + rng.below(40);
    std::string out;
    for (std::size_t i = 0; i < length; ++i) out.push_back(alphabet[rng.below(sizeof(alphabet) - 1)]);
    return out;
}

bool same(const std::unordered_set<std::string>& real, const gnu_order::string_set& ours, const char* after,
          std::size_t round) {
    const std::vector<std::string> a(real.begin(), real.end());
    const std::vector<std::string> b(ours.begin(), ours.end());
    if (a == b && real.size() == ours.size()) return true;
    std::printf("FAIL round %zu after %s: %zu element(s) in libstdc++'s, %zu in ours\n", round, after, a.size(),
                b.size());
    for (std::size_t i = 0; i < a.size() && i < b.size(); ++i) {
        if (a[i] != b[i]) {
            std::printf("  first difference at %zu: %s / %s\n", i, a[i].c_str(), b[i].c_str());
            break;
        }
    }
    return false;
}

}  // namespace

int main(int argc, char** argv) {
    const std::size_t rounds = argc > 1 ? std::strtoull(argv[1], nullptr, 10) : 2000;
    Rng rng{0x9e3779b97f4a7c15ull};

    // The hash by itself first, so a failure below is not mistaken for it.
    for (std::size_t i = 0; i < 20000; ++i) {
        const std::string text = i == 0 ? std::string() : word(rng);
        if (std::hash<std::string>{}(text) != gnu_order::hash_bytes(text.data(), text.size())) {
            std::printf("FAIL the hash of %s\n", text.c_str());
            return 1;
        }
    }

    std::size_t largest = 0;
    for (std::size_t round = 0; round < rounds; ++round) {
        std::unordered_set<std::string> real;
        gnu_order::string_set ours;
        std::vector<std::string> seen;
        // Mostly the size of a template's outcomes, sometimes large enough to
        // grow through several bucket counts.
        const std::size_t steps = round % 50 == 0 ? 3000 : 1 + rng.below(60);
        for (std::size_t step = 0; step < steps; ++step) {
            const std::size_t choice = rng.below(10);
            if (choice < 6 || seen.empty()) {
                const std::string made = word(rng);
                seen.push_back(made);
                const bool a = real.insert(made).second;
                const bool b = ours.insert(made).second;
                if (a != b || !same(real, ours, "an insert", round)) return 1;
            } else if (choice < 7) {
                const std::string& again = seen[rng.below(seen.size())];
                const bool a = real.insert(again).second;
                const bool b = ours.insert(again).second;
                if (a != b || !same(real, ours, "inserting something seen", round)) return 1;
            } else if (choice < 9) {
                const std::string& gone = seen[rng.below(seen.size())];
                const auto a = real.find(gone);
                const auto b = ours.find(gone);
                if ((a == real.end()) != (b == ours.end())) {
                    std::printf("FAIL round %zu: find disagrees\n", round);
                    return 1;
                }
                if (a != real.end()) {
                    real.erase(a);
                    ours.erase(b);
                }
                if (!same(real, ours, "an erase", round)) return 1;
            } else {
                // What `combine_enantiomers_into_racemic` does: copy, change
                // the copy, move it back over the original.
                std::unordered_set<std::string> real_copy{real};
                gnu_order::string_set our_copy{ours};
                if (!same(real_copy, our_copy, "a copy", round)) return 1;
                const std::string made = word(rng);
                seen.push_back(made);
                real_copy.insert(made);
                our_copy.insert(made);
                real = std::move(real_copy);
                ours = std::move(our_copy);
                if (!same(real, ours, "a move back", round)) return 1;
            }
            if (real.size() > largest) largest = real.size();
        }
    }
    std::printf("gnu_order: %zu round(s), the largest set %zu, the same order as libstdc++ %d throughout\n", rounds,
                largest, __GLIBCXX__);
    return 0;
}
