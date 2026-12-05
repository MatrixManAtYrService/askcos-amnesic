// A set of strings that iterates in the order libstdc++'s
// `std::unordered_set<std::string>` does.
//
// rdchiral_cpp collects a template's outcomes in an unordered set and hands
// them back in the set's iteration order. That order is whatever the standard
// library's hash table makes of it, and it is not incidental: when two
// outcomes score exactly the same, the order they came out in is the order a
// search meets them in. Upstream's rdchiral is built with GCC, so its order is
// libstdc++'s. Emscripten links libc++, whose table is a different table, so
// the same template on the same molecule gave the same outcomes in another
// order, and a search over them a differently shaped tree.
//
// This is libstdc++'s table, as far as iteration order goes: its string hash
// (the 64-bit Murmur variant in libsupc++/hash_bytes.cc, with the seed
// `std::hash` uses), its prime bucket counts and growth rule
// (src/c++11/hashtable_c++0x.cc), and the way it threads every node on one
// singly linked list with each bucket pointing at the node *before* its first
// (include/bits/hashtable.h: `_M_insert_bucket_begin`, `_M_rehash`,
// `_M_erase`, `_M_assign`). Read from GCC 14.3; the functions are named in
// the comments below so a reader can hold the two side by side.
//
// Only what rdchiral_cpp uses is here. `nix/chem/gnu_order_test.cpp` runs the
// same operations through this and through the real thing under GCC and
// requires the same order; a build cannot show that upstream's binary was
// compiled against a libstdc++ that agrees with 14.3, which is the
// fermenter's job.
#pragma once

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <iterator>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace gnu_order {

// `std::_Hash_bytes(ptr, len, 0xc70f6907)` where `size_t` is 64 bits, which
// is every platform upstream runs on. Spelled with `uint64_t` because here
// `size_t` is 32.
inline std::uint64_t hash_bytes(const char* buf, std::size_t len) {
    const std::uint64_t mul = (std::uint64_t{0xc6a4a793UL} << 32) + std::uint64_t{0x5bd1e995UL};
    const auto shift_mix = [](std::uint64_t v) { return v ^ (v >> 47); };
    const std::size_t aligned = len & ~std::size_t{0x7};
    const char* const end = buf + aligned;
    std::uint64_t hash = std::uint64_t{0xc70f6907UL} ^ (std::uint64_t{len} * mul);
    for (const char* p = buf; p != end; p += 8) {
        // `unaligned_load`: the eight bytes as the machine has them, and the
        // machines in question are little-endian.
        std::uint64_t word = 0;
        for (int i = 7; i >= 0; --i) word = (word << 8) + static_cast<unsigned char>(p[i]);
        const std::uint64_t data = shift_mix(word * mul) * mul;
        hash ^= data;
        hash *= mul;
    }
    if ((len & 0x7) != 0) {
        // `load_bytes`.
        std::uint64_t data = 0;
        for (int n = static_cast<int>(len & 0x7) - 1; n >= 0; --n) {
            data = (data << 8) + static_cast<unsigned char>(end[n]);
        }
        hash ^= data;
        hash *= mul;
    }
    hash = shift_mix(hash) * mul;
    hash = shift_mix(hash);
    return hash;
}

class string_set {
    struct base {
        base* next = nullptr;
    };
    struct node : base {
        std::string value;
        std::uint64_t code;
        node(const std::string& v, std::uint64_t c) : value(v), code(c) {}
    };

  public:
    class const_iterator {
      public:
        using iterator_category = std::forward_iterator_tag;
        using value_type = std::string;
        using difference_type = std::ptrdiff_t;
        using pointer = const std::string*;
        using reference = const std::string&;

        const_iterator() = default;
        reference operator*() const { return at->value; }
        pointer operator->() const { return &at->value; }
        const_iterator& operator++() {
            at = static_cast<node*>(at->next);
            return *this;
        }
        const_iterator operator++(int) {
            const_iterator was = *this;
            ++*this;
            return was;
        }
        bool operator==(const const_iterator& other) const { return at == other.at; }
        bool operator!=(const const_iterator& other) const { return at != other.at; }

      private:
        friend class string_set;
        explicit const_iterator(node* n) : at(n) {}
        node* at = nullptr;
    };
    using iterator = const_iterator;
    using value_type = std::string;

    // A default-constructed table has one bucket and has allocated nothing.
    string_set() : buckets_(1, nullptr) {}

    // `_M_assign`: the same bucket count and the same order, node for node.
    string_set(const string_set& other)
        : buckets_(other.buckets_.size(), nullptr), count_(other.count_), next_resize_(other.next_resize_) {
        base* prev = &before_;
        for (node* from = other.first(); from; from = static_cast<node*>(from->next)) {
            node* made = new node(from->value, from->code);
            prev->next = made;
            const std::size_t bkt = index(made);
            if (!buckets_[bkt]) buckets_[bkt] = prev;
            prev = made;
        }
    }

    string_set(string_set&& other) noexcept : string_set() { swap(other); }

    string_set& operator=(string_set other) noexcept {
        swap(other);
        return *this;
    }

    ~string_set() {
        node* at = first();
        while (at) {
            node* next = static_cast<node*>(at->next);
            delete at;
            at = next;
        }
    }

    const_iterator begin() const { return const_iterator(first()); }
    const_iterator end() const { return const_iterator(nullptr); }
    std::size_t size() const { return count_; }
    bool empty() const { return count_ == 0; }

    const_iterator find(const std::string& key) const {
        const std::uint64_t code = hash_bytes(key.data(), key.size());
        base* prev = before(code % buckets_.size(), key, code);
        return const_iterator(prev ? static_cast<node*>(prev->next) : nullptr);
    }

    std::size_t count(const std::string& key) const { return find(key) == end() ? 0 : 1; }

    // `_M_insert_unique` then `_M_insert_unique_node`.
    std::pair<const_iterator, bool> insert(const std::string& key) {
        const std::uint64_t code = hash_bytes(key.data(), key.size());
        std::size_t bkt = code % buckets_.size();
        if (base* prev = before(bkt, key, code)) {
            return {const_iterator(static_cast<node*>(prev->next)), false};
        }
        const std::size_t wanted = need_rehash(buckets_.size(), count_, 1);
        if (wanted != 0) {
            rehash(wanted);
            bkt = code % buckets_.size();
        }
        node* made = new node(key, code);
        // `_M_insert_bucket_begin`: always at the beginning of its bucket.
        if (buckets_[bkt]) {
            made->next = buckets_[bkt]->next;
            buckets_[bkt]->next = made;
        } else {
            // An empty bucket's node goes at the front of the whole list, and
            // the bucket that used to start there now starts after it.
            made->next = before_.next;
            before_.next = made;
            if (made->next) buckets_[index(static_cast<node*>(made->next))] = made;
            buckets_[bkt] = &before_;
        }
        count_ += 1;
        return {const_iterator(made), true};
    }

    // `erase(const_iterator)` then `_M_erase`.
    const_iterator erase(const_iterator where) {
        node* gone = where.at;
        const std::size_t bkt = index(gone);
        base* prev = buckets_[bkt];
        while (prev->next != gone) prev = prev->next;
        node* next = static_cast<node*>(gone->next);
        if (prev == buckets_[bkt]) {
            // `_M_remove_bucket_begin`.
            const std::size_t next_bkt = next ? index(next) : 0;
            if (!next) {
                buckets_[bkt] = nullptr;
            } else if (next_bkt != bkt) {
                buckets_[next_bkt] = buckets_[bkt];
                buckets_[bkt] = nullptr;
            }
        } else if (next) {
            const std::size_t next_bkt = index(next);
            if (next_bkt != bkt) buckets_[next_bkt] = prev;
        }
        prev->next = gone->next;
        delete gone;
        count_ -= 1;
        return const_iterator(next);
    }

    void swap(string_set& other) noexcept {
        std::swap(before_.next, other.before_.next);
        buckets_.swap(other.buckets_);
        std::swap(count_, other.count_);
        std::swap(next_resize_, other.next_resize_);
        // A bucket whose first node is the list's first points at the table's
        // own `before_`, which does not move with the buckets.
        repoint(other.before_);
        other.repoint(before_);
    }

  private:
    node* first() const { return static_cast<node*>(before_.next); }
    std::size_t index(const node* n) const { return n->code % buckets_.size(); }

    void repoint(const base& was) {
        for (base*& bucket : buckets_) {
            if (bucket == &was) bucket = &before_;
        }
    }

    // `_M_find_before_node`: the node before the one holding `key`, or null.
    base* before(std::size_t bkt, const std::string& key, std::uint64_t code) const {
        base* prev = buckets_[bkt];
        if (!prev) return nullptr;
        for (node* at = static_cast<node*>(prev->next);; at = static_cast<node*>(at->next)) {
            if (at->code == code && at->value == key) return prev;
            if (!at->next || index(static_cast<node*>(at->next)) != bkt) return nullptr;
            prev = at;
        }
    }

    // `_Prime_rehash_policy::_M_need_rehash` with a load factor of one: the
    // bucket count to move to, or 0 to stay.
    std::size_t need_rehash(std::size_t n_bkt, std::size_t n_elt, std::size_t n_ins) {
        if (n_elt + n_ins <= next_resize_) return 0;
        // Nothing allocated yet starts at eleven, which the table below turns
        // into thirteen.
        const std::size_t least = next_resize_ ? 0 : 11;
        const double min_bkts = static_cast<double>(n_elt + n_ins > least ? n_elt + n_ins : least);
        if (min_bkts >= static_cast<double>(n_bkt)) {
            const std::size_t floor = static_cast<std::size_t>(std::floor(min_bkts)) + 1;
            return next_bkt(floor > n_bkt * 2 ? floor : n_bkt * 2);
        }
        next_resize_ = n_bkt;
        return 0;
    }

    // `_Prime_rehash_policy::_M_next_bkt`.
    std::size_t next_bkt(std::size_t n) {
        static const unsigned char fast[] = {2, 2, 2, 3, 5, 5, 7, 7, 11, 11, 11, 11, 13, 13};
        if (n < sizeof(fast)) {
            if (n == 0) return 1;
            next_resize_ = fast[n];
            return fast[n];
        }
        // `__prime_list` from its seventh entry, as far as fifty million. A
        // template with more outcomes than that is not one this has met, and
        // it says so rather than guess.
        static const unsigned long primes[] = {
            17ul, 19ul, 23ul, 29ul, 31ul,
            37ul, 41ul, 43ul, 47ul, 53ul, 59ul, 61ul, 67ul, 71ul, 73ul, 79ul,
            83ul, 89ul, 97ul, 103ul, 109ul, 113ul, 127ul, 137ul, 139ul, 149ul,
            157ul, 167ul, 179ul, 193ul, 199ul, 211ul, 227ul, 241ul, 257ul,
            277ul, 293ul, 313ul, 337ul, 359ul, 383ul, 409ul, 439ul, 467ul,
            503ul, 541ul, 577ul, 619ul, 661ul, 709ul, 761ul, 823ul, 887ul,
            953ul, 1031ul, 1109ul, 1193ul, 1289ul, 1381ul, 1493ul, 1613ul,
            1741ul, 1879ul, 2029ul, 2179ul, 2357ul, 2549ul, 2753ul, 2971ul,
            3209ul, 3469ul, 3739ul, 4027ul, 4349ul, 4703ul, 5087ul, 5503ul,
            5953ul, 6427ul, 6949ul, 7517ul, 8123ul, 8783ul, 9497ul, 10273ul,
            11113ul, 12011ul, 12983ul, 14033ul, 15173ul, 16411ul, 17749ul,
            19183ul, 20753ul, 22447ul, 24281ul, 26267ul, 28411ul, 30727ul,
            33223ul, 35933ul, 38873ul, 42043ul, 45481ul, 49201ul, 53201ul,
            57557ul, 62233ul, 67307ul, 72817ul, 78779ul, 85229ul, 92203ul,
            99733ul, 107897ul, 116731ul, 126271ul, 136607ul, 147793ul,
            159871ul, 172933ul, 187091ul, 202409ul, 218971ul, 236897ul,
            256279ul, 277261ul, 299951ul, 324503ul, 351061ul, 379787ul,
            410857ul, 444487ul, 480881ul, 520241ul, 562841ul, 608903ul,
            658753ul, 712697ul, 771049ul, 834181ul, 902483ul, 976369ul,
            1056323ul, 1142821ul, 1236397ul, 1337629ul, 1447153ul, 1565659ul,
            1693859ul, 1832561ul, 1982627ul, 2144977ul, 2320627ul, 2510653ul,
            2716249ul, 2938679ul, 3179303ul, 3439651ul, 3721303ul, 4026031ul,
            4355707ul, 4712381ul, 5098259ul, 5515729ul, 5967347ul, 6456007ul,
            6984629ul, 7556579ul, 8175383ul, 8844859ul, 9569143ul, 10352717ul,
            11200489ul, 12117689ul, 13109983ul, 14183539ul, 15345007ul,
            16601593ul, 17961079ul, 19431899ul, 21023161ul, 22744717ul,
            24607243ul, 26622317ul, 28802401ul, 31160981ul, 33712729ul,
            36473443ul, 39460231ul, 42691603ul, 46187573ul, 49969847ul,
        };
        for (unsigned long prime : primes) {
            if (prime >= n) {
                next_resize_ = prime;
                return prime;
            }
        }
        throw std::length_error("gnu_order::string_set: more elements than its prime list covers");
    }

    // `_M_rehash` for unique keys: walk the list in order and thread it again.
    void rehash(std::size_t bkt_count) {
        std::vector<base*> fresh(bkt_count, nullptr);
        node* at = first();
        before_.next = nullptr;
        std::size_t begin_bkt = 0;
        while (at) {
            node* next = static_cast<node*>(at->next);
            const std::size_t bkt = at->code % bkt_count;
            if (!fresh[bkt]) {
                at->next = before_.next;
                before_.next = at;
                fresh[bkt] = &before_;
                if (at->next) fresh[begin_bkt] = at;
                begin_bkt = bkt;
            } else {
                at->next = fresh[bkt]->next;
                fresh[bkt]->next = at;
            }
            at = next;
        }
        buckets_.swap(fresh);
    }

    base before_;
    std::vector<base*> buckets_;
    std::size_t count_ = 0;
    std::size_t next_resize_ = 0;
};

}  // namespace gnu_order
