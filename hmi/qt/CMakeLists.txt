cmake_minimum_required(VERSION 3.16)

project(gateway_hmi VERSION 1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 6.2 REQUIRED COMPONENTS Core Gui Widgets Network)

qt_add_executable(gateway-hmi
    main.cpp
    hmi_client.cpp
    hmi_client.h
    main_window.cpp
    main_window.h
    overview_page.cpp
    overview_page.h
    route_page.cpp
    route_page.h
    route_tile.cpp
    route_tile.h
    events_page.cpp
    events_page.h
    formatting.cpp
    formatting.h
    theme.cpp
    theme.h
)

target_link_libraries(gateway-hmi PRIVATE
    Qt6::Core
    Qt6::Gui
    Qt6::Widgets
    Qt6::Network
)

if(NOT MSVC)
    target_compile_options(gateway-hmi PRIVATE -Wall -Wextra)
endif()

install(TARGETS gateway-hmi RUNTIME DESTINATION bin)
