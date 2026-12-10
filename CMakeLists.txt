cmake_minimum_required(VERSION 3.16)
project(aether_core)

find_package(pybind11 REQUIRED)

pybind11_add_module(aether_core src/core.cpp src/sha256.cpp)

target_include_directories(aether_core PRIVATE src/)
target_compile_features(aether_core PRIVATE cxx_std_17)

find_package(Threads REQUIRED)
target_link_libraries(aether_core PRIVATE Threads::Threads)

# -DAV_SANITIZE=address,undefined (or thread) for the CI sanitizer jobs.
set(AV_SANITIZE "" CACHE STRING "Sanitizers to build aether_core with")
if(AV_SANITIZE AND NOT MSVC)
  target_compile_options(aether_core PRIVATE -fsanitize=${AV_SANITIZE} -fno-omit-frame-pointer -g -O1)
  target_link_options(aether_core PRIVATE -fsanitize=${AV_SANITIZE})
endif()
