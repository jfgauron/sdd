# C++ runtime for sdd specs (also used to test C code): generated tests, contract and
# interface guards, coverage. Built on GoogleTest, nlohmann/json and valijson.
#
# Use it from a project with:
#
#   add_subdirectory(vendor/sdd/src/sdd/runtimes/cpp sdd)
#   add_executable(spec_tests tests/spec.cpp)
#   target_link_libraries(spec_tests PRIVATE sdd::runtime)
#
# Dependencies come from the system (the devcontainer installs them with apt) or, when
# missing, are downloaded with FetchContent.
cmake_minimum_required(VERSION 3.20)
project(sdd_runtime LANGUAGES CXX)

include(FetchContent)
if(POLICY CMP0135)
  cmake_policy(SET CMP0135 NEW)  # downloaded files get the extraction time
endif()

find_package(GTest QUIET)
if(NOT TARGET GTest::gtest)
  FetchContent_Declare(googletest
    URL https://github.com/google/googletest/archive/refs/tags/v1.14.0.tar.gz)
  set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
  set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
  FetchContent_MakeAvailable(googletest)
endif()

find_package(nlohmann_json 3.10 QUIET)
if(NOT TARGET nlohmann_json::nlohmann_json)
  FetchContent_Declare(nlohmann_json
    URL https://github.com/nlohmann/json/releases/download/v3.11.3/json.tar.xz)
  FetchContent_MakeAvailable(nlohmann_json)
endif()

find_package(valijson QUIET)
if(NOT TARGET valijson)
  FetchContent_Declare(valijson
    URL https://github.com/tristanpenman/valijson/archive/refs/tags/v1.0.2.tar.gz)
  FetchContent_GetProperties(valijson)
  if(NOT valijson_POPULATED)
    FetchContent_Populate(valijson)
  endif()
  add_library(valijson INTERFACE)
  target_include_directories(valijson SYSTEM INTERFACE ${valijson_SOURCE_DIR}/include)
  target_compile_definitions(valijson INTERFACE VALIJSON_USE_EXCEPTIONS=1)
endif()

add_library(sdd_runtime STATIC
  src/contract.cpp
  src/interface.cpp
  src/ir.cpp
  src/runner.cpp
  src/session.cpp
  src/workers.cpp)
add_library(sdd::runtime ALIAS sdd_runtime)
target_include_directories(sdd_runtime PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_compile_features(sdd_runtime PUBLIC cxx_std_17)
target_link_libraries(sdd_runtime
  PUBLIC GTest::gtest nlohmann_json::nlohmann_json
  PRIVATE valijson)

# The runtime's own tests (when built on its own): `ctest --test-dir build`.
if(PROJECT_IS_TOP_LEVEL)
  enable_testing()
  add_executable(calc_scenarios tests/calc_scenarios.cpp)
  target_link_libraries(calc_scenarios PRIVATE sdd::runtime)
  add_executable(runtime_tests tests/runtime_tests.cpp tests/unit_tests.cpp)
  target_link_libraries(runtime_tests PRIVATE sdd::runtime GTest::gtest_main)
  target_compile_definitions(runtime_tests PRIVATE
    CALC_SCENARIOS="$<TARGET_FILE:calc_scenarios>"
    RUNTIME_DIR="${CMAKE_CURRENT_SOURCE_DIR}")
  add_dependencies(runtime_tests calc_scenarios)
  add_test(NAME runtime_tests COMMAND runtime_tests)
endif()
