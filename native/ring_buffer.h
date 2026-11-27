// ============================================================================
// HONYAKUKUN WASAPI CAPTURE ENGINE - LOCK-FREE SPSC CIRCULAR RING BUFFER
// File: native/ring_buffer.h
// Description: Real-time, wait-free, cache-aligned single-producer
//              single-consumer circular ring buffer (rtrb pattern).
// ============================================================================

#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <algorithm>
#include <malloc.h>

namespace honyakukun {

// Default capacity: 2.0s at 48kHz stereo float = 96,000 frames * 2 channels = 192,000 float samples
// 192,000 * 4 bytes = 768,000 bytes (768 KB decimal, ~750 KiB binary)
constexpr size_t DEFAULT_RING_BUFFER_CAPACITY_SAMPLES = 192000;

class SpscRingBuffer {
private:
    // 64-byte aligned producer control block to prevent false sharing
    struct alignas(64) ProducerControl {
        std::atomic<size_t> write_index{0};
        uint8_t padding[64 - sizeof(std::atomic<size_t>)];
    };

    // 64-byte aligned consumer control block to prevent false sharing
    struct alignas(64) ConsumerControl {
        std::atomic<size_t> read_index{0};
        uint8_t padding[64 - sizeof(std::atomic<size_t>)];
    };

    ProducerControl m_producer;
    ConsumerControl m_consumer;

    float* m_buffer{nullptr};
    size_t m_capacity{0};
    std::atomic<uint64_t> m_droppedSamples{0};

public:
    explicit SpscRingBuffer(size_t capacitySamples = DEFAULT_RING_BUFFER_CAPACITY_SAMPLES)
        : m_capacity(capacitySamples)
    {
        // Allocate 64-byte cache-line aligned memory
        m_buffer = static_cast<float*>(_aligned_malloc(m_capacity * sizeof(float), 64));
        if (m_buffer) {
            std::memset(m_buffer, 0, m_capacity * sizeof(float));
        }
        m_producer.write_index.store(0, std::memory_order_relaxed);
        m_consumer.read_index.store(0, std::memory_order_relaxed);
    }

    ~SpscRingBuffer() {
        if (m_buffer) {
            _aligned_free(m_buffer);
            m_buffer = nullptr;
        }
    }

    // Non-copyable, non-movable
    SpscRingBuffer(const SpscRingBuffer&) = delete;
    SpscRingBuffer& operator=(const SpscRingBuffer&) = delete;

    size_t Capacity() const noexcept {
        return m_capacity;
    }

    void Reset() noexcept {
        m_producer.write_index.store(0, std::memory_order_seq_cst);
        m_consumer.read_index.store(0, std::memory_order_seq_cst);
        m_droppedSamples.store(0, std::memory_order_relaxed);
    }

    // Number of samples available to read
    size_t AvailableRead() const noexcept {
        const size_t w = m_producer.write_index.load(std::memory_order_acquire);
        const size_t r = m_consumer.read_index.load(std::memory_order_relaxed);
        return w - r;
    }

    // Number of samples free to write
    size_t AvailableWrite() const noexcept {
        const size_t r = m_consumer.read_index.load(std::memory_order_acquire);
        const size_t w = m_producer.write_index.load(std::memory_order_relaxed);
        const size_t occupied = w - r;
        return (occupied < m_capacity) ? (m_capacity - occupied) : 0;
    }

    // Producer method: write samples into buffer. Lock-free & wait-free.
    size_t Write(const float* src, size_t count) noexcept {
        if (!m_buffer || !src || count == 0) return 0;

        const size_t w = m_producer.write_index.load(std::memory_order_relaxed);
        const size_t r = m_consumer.read_index.load(std::memory_order_acquire);
        const size_t occupied = w - r;
        const size_t freeSpace = (occupied < m_capacity) ? (m_capacity - occupied) : 0;

        const size_t toWrite = (std::min)(count, freeSpace);
        if (toWrite < count) {
            m_droppedSamples.fetch_add(count - toWrite, std::memory_order_relaxed);
        }

        if (toWrite == 0) return 0;

        const size_t writePos = w % m_capacity;
        const size_t chunk1 = (std::min)(toWrite, m_capacity - writePos);
        std::memcpy(&m_buffer[writePos], src, chunk1 * sizeof(float));

        const size_t chunk2 = toWrite - chunk1;
        if (chunk2 > 0) {
            std::memcpy(&m_buffer[0], src + chunk1, chunk2 * sizeof(float));
        }

        m_producer.write_index.store(w + toWrite, std::memory_order_release);
        return toWrite;
    }

    // Producer method: write silence (zeroes) without dynamic allocation.
    size_t WriteZeroes(size_t count) noexcept {
        if (!m_buffer || count == 0) return 0;

        const size_t w = m_producer.write_index.load(std::memory_order_relaxed);
        const size_t r = m_consumer.read_index.load(std::memory_order_acquire);
        const size_t occupied = w - r;
        const size_t freeSpace = (occupied < m_capacity) ? (m_capacity - occupied) : 0;

        const size_t toWrite = (std::min)(count, freeSpace);
        if (toWrite < count) {
            m_droppedSamples.fetch_add(count - toWrite, std::memory_order_relaxed);
        }

        if (toWrite == 0) return 0;

        const size_t writePos = w % m_capacity;
        const size_t chunk1 = (std::min)(toWrite, m_capacity - writePos);
        std::memset(&m_buffer[writePos], 0, chunk1 * sizeof(float));

        const size_t chunk2 = toWrite - chunk1;
        if (chunk2 > 0) {
            std::memset(&m_buffer[0], 0, chunk2 * sizeof(float));
        }

        m_producer.write_index.store(w + toWrite, std::memory_order_release);
        return toWrite;
    }

    // Consumer method: read samples from buffer. Lock-free & wait-free.
    size_t Read(float* dest, size_t maxCount) noexcept {
        if (!m_buffer || !dest || maxCount == 0) return 0;

        const size_t r = m_consumer.read_index.load(std::memory_order_relaxed);
        const size_t w = m_producer.write_index.load(std::memory_order_acquire);
        const size_t available = w - r;

        const size_t toRead = (std::min)(maxCount, available);
        if (toRead == 0) return 0;

        const size_t readPos = r % m_capacity;
        const size_t chunk1 = (std::min)(toRead, m_capacity - readPos);
        std::memcpy(dest, &m_buffer[readPos], chunk1 * sizeof(float));

        const size_t chunk2 = toRead - chunk1;
        if (chunk2 > 0) {
            std::memcpy(dest + chunk1, &m_buffer[0], chunk2 * sizeof(float));
        }

        m_consumer.read_index.store(r + toRead, std::memory_order_release);
        return toRead;
    }

    uint64_t GetDroppedSamples() const noexcept {
        return m_droppedSamples.load(std::memory_order_relaxed);
    }
};

} // namespace honyakukun
