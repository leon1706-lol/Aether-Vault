cmake_minimum_required(VERSION 3.16)
project(aether_core)

find_package(pybind11 REQUIRED)

pybind11_add_module(aether_core src/core.cpp src/materialize.cpp src/commit_writer.cpp src/net_http.cpp
    src/net_fetch.cpp src/sha256.cpp)

target_include_directories(aether_core PRIVATE src/)
target_compile_features(aether_core PRIVATE cxx_std_17)

find_package(Threads REQUIRED)
target_link_libraries(aether_core PRIVATE Threads::Threads)
# TLS for the native transfers comes from the system (see net_http.h).
if(WIN32)
  target_link_libraries(aether_core PRIVATE winhttp ws2_32)
elseif(APPLE)
  target_compile_options(aether_core PRIVATE -fblocks)
  target_link_libraries(aether_core PRIVATE "-framework Network" "-framework Security")
else()
  find_package(OpenSSL QUIET)
  if(OPENSSL_FOUND)
    target_compile_definitions(aether_core PRIVATE AV_WITH_OPENSSL)
    target_link_libraries(aether_core PRIVATE OpenSSL::SSL OpenSSL::Crypto)
  endif()
endif()

# -DAV_SANITIZE=address,undefined (or thread) for the CI sanitizer jobs.
set(AV_SANITIZE "" CACHE STRING "Sanitizers to build aether_core with")
if(AV_SANITIZE AND NOT MSVC)
  target_compile_options(aether_core PRIVATE -fsanitize=${AV_SANITIZE} -fno-omit-frame-pointer -g -O1)
  target_link_options(aether_core PRIVATE -fsanitize=${AV_SANITIZE})
endif()
