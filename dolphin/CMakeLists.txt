# Complemento de Lázaro Nubes para Dolphin (KDE Plasma 6).
# Lo compila e instala «./instalar.sh --dolphin». A mano:
#   cmake -B /tmp/nubes-dolphin -S dolphin -DCMAKE_INSTALL_PREFIX=/usr
#   cmake --build /tmp/nubes-dolphin
#   sudo cmake --install /tmp/nubes-dolphin
cmake_minimum_required(VERSION 3.16)
project(nubes_dolphin LANGUAGES CXX)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_VISIBILITY_PRESET hidden)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 REQUIRED COMPONENTS Core Network)
find_package(KF6KIO REQUIRED)

add_library(nubes_dolphin MODULE nubes_dolphin.cpp)
set_target_properties(nubes_dolphin PROPERTIES PREFIX "")
target_link_libraries(nubes_dolphin PRIVATE Qt6::Core Qt6::Network KF6::KIOCore)

# Donde Dolphin busca los complementos de íconos: la carpeta de complementos de Qt
if(NOT DEFINED CARPETA_COMPLEMENTOS)
    if(IS_ABSOLUTE "${QT6_INSTALL_PLUGINS}")
        set(CARPETA_COMPLEMENTOS "${QT6_INSTALL_PLUGINS}")
    else()
        set(CARPETA_COMPLEMENTOS "${QT6_INSTALL_PREFIX}/${QT6_INSTALL_PLUGINS}")
    endif()
endif()
install(TARGETS nubes_dolphin LIBRARY DESTINATION "${CARPETA_COMPLEMENTOS}/kf6/overlayicon")
