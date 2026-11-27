cmake_minimum_required(VERSION 3.16)
project(wasapi_capture LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_definitions(
    -DWIN32_LEAN_AND_MEAN
    -D_WIN32_WINNT=0x0A00
    -DNTDDI_VERSION=0x0A000008
    -DWASAPI_CAPTURE_EXPORTS
)

add_library(wasapi_capture SHARED
    wasapi_capture.cpp
    wasapi_capture.h
    ring_buffer.h
)

target_link_libraries(wasapi_capture PRIVATE
    ole32
    avrt
    mmdevapi
    windowsapp
)

set_target_properties(wasapi_capture PROPERTIES
    OUTPUT_NAME "wasapi_capture"
    PREFIX ""
    SUFFIX ".dll"
)
