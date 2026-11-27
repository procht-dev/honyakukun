import ctranslate2

print("CTranslate2 version:", ctranslate2.__version__)
print("CUDA device count:", ctranslate2.get_cuda_device_count())
if ctranslate2.get_cuda_device_count() > 0:
    for i in range(ctranslate2.get_cuda_device_count()):
        print(f"Device {i}: compute capability: {ctranslate2.get_device_info(i)}")
