# Unified Dependency Discovery
#
# Centralizes all find_package() calls so CMakeLists.txt files elsewhere just link against the
# resulting targets. Grows as each modernization phase actually needs a dependency - see
# Agent/plans_wip/modernization_cmake_vcpkg.md for what's expected when.

# --- Phase 1 (DirectDraw compatibility-shim path) ---
find_package(directx-headers CONFIG REQUIRED)

# --- Movies (Agent/plans_wip/movies.md, owner-approved 2026-12-12) ---
# dav1d (BSD-2) decodes the AV1 video of the offline-transcoded movie cache; opus (BSD-3) decodes
# the audio. Both are permissively licensed and only used by the movie backend (CODE/VQANEW.CPP);
# no Bink 2 / AGPL code is linked into the game.
#
# dav1d 1.5.x ships no CMake config package (only dav1d.pc + headers + import lib) - build the
# IMPORTED target ourselves, same pattern as the miniaudio note below.
find_path(DAV1D_INCLUDE_DIR NAMES dav1d/dav1d.h REQUIRED)
find_library(DAV1D_LIBRARY NAMES dav1d REQUIRED)
if(NOT TARGET dav1d::dav1d)
    add_library(dav1d::dav1d UNKNOWN IMPORTED)
    set_target_properties(dav1d::dav1d PROPERTIES
        INTERFACE_INCLUDE_DIRECTORIES "${DAV1D_INCLUDE_DIR}"
        IMPORTED_LOCATION "${DAV1D_LIBRARY}")
endif()
find_package(Opus CONFIG REQUIRED)

# miniaudio (single public-domain header, no CMake config shipped by the vcpkg port): build the
# INTERFACE target ourselves from the header path once it's added to vcpkg.json in Phase 1.
# find_path(MINIAUDIO_INCLUDE_DIR NAMES miniaudio.h REQUIRED)
# if(NOT TARGET miniaudio::miniaudio)
#     add_library(miniaudio::miniaudio INTERFACE IMPORTED)
#     set_target_properties(miniaudio::miniaudio PROPERTIES
#         INTERFACE_INCLUDE_DIRECTORIES "${MINIAUDIO_INCLUDE_DIR}")
# endif()

# --- Phase 4 (SDL3 + Vulkan/DX12 + Dear ImGui) - not wired up yet ---
# find_package(SDL3 CONFIG REQUIRED)
# find_package(Vulkan REQUIRED)
# find_package(imgui CONFIG REQUIRED)

# --- Testing ---
if(BUILD_TESTS)
    find_package(GTest CONFIG REQUIRED)
endif()
