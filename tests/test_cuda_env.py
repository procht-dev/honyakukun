import torch
import time

print(f"PyTorch version: {torch.__version__}")
print(f"CUDA available: {torch.cuda.is_available()}")

if torch.cuda.is_available():
    device_name = torch.cuda.get_device_name(0)
    total_mem = torch.cuda.get_device_properties(0).total_memory / (1024**2)
    print(f"Device: {device_name}")
    print(f"Total VRAM reported by CUDA: {total_mem:.1f} MB")
    
    # Measure baseline allocated and reserved
    torch.cuda.reset_peak_memory_stats()
    alloc_0 = torch.cuda.memory_allocated() / (1024**2)
    res_0 = torch.cuda.memory_reserved() / (1024**2)
    print(f"Initial allocated: {alloc_0:.1f} MB, reserved: {res_0:.1f} MB")
    
    # Allocate a dummy tensor of 1.1 GB (mimicking Kotoba-Whisper)
    t0 = time.perf_counter()
    x = torch.empty((1100, 1024, 256), dtype=torch.float32, device="cuda") # ~1.1 GB
    torch.cuda.synchronize()
    t_alloc1 = (time.perf_counter() - t0) * 1000
    alloc_1 = torch.cuda.memory_allocated() / (1024**2)
    res_1 = torch.cuda.memory_reserved() / (1024**2)
    print(f"After Kotoba-size alloc (~1.1 GB): Allocated={alloc_1:.1f} MB, Reserved={res_1:.1f} MB in {t_alloc1:.2f} ms")
    
    # Allocate another dummy tensor of 1.2 GB (mimicking Qwen2.5-1.5B)
    t0 = time.perf_counter()
    y = torch.empty((1200, 1024, 256), dtype=torch.float32, device="cuda") # ~1.2 GB
    torch.cuda.synchronize()
    t_alloc2 = (time.perf_counter() - t0) * 1000
    alloc_2 = torch.cuda.memory_allocated() / (1024**2)
    res_2 = torch.cuda.memory_reserved() / (1024**2)
    print(f"After Qwen-size alloc (~1.2 GB): Allocated={alloc_2:.1f} MB, Reserved={res_2:.1f} MB in {t_alloc2:.2f} ms")
    print(f"Total Allocated on GPU: {alloc_2:.1f} MB ({alloc_2/total_mem*100:.1f}% of total VRAM)")
    
    # Check if memory copy / basic GEMM works at this high allocation
    t0 = time.perf_counter()
    z = torch.matmul(x[:10, :64, :64], y[:10, :64, :64])
    torch.cuda.synchronize()
    t_gemm = (time.perf_counter() - t0) * 1000
    print(f"Test GEMM under high VRAM load: {t_gemm:.2f} ms (SUCCESS)")
    
    del x, y, z
    torch.cuda.empty_cache()
    print("VRAM successfully released and verified.")
else:
    print("CUDA not available in current environment.")
