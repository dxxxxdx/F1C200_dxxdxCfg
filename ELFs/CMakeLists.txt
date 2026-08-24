cmake_minimum_required(VERSION 3.16)

# 必须放在 project() 前面
set(CMAKE_SYSTEM_NAME Linux)
set(CMAKE_SYSTEM_PROCESSOR arm)

set(CMAKE_SYSROOT
        "/home/dxxdx/pub/soc/buildroot/output/host/arm-dxxdx-linux-gnueabi/sysroot"
)

set(CMAKE_FIND_ROOT_PATH
        "${CMAKE_SYSROOT}"
)

set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)

project(F1C200sMPU6050 C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

add_executable(F1C200sMPU6050
        main.c
        MPU6050.c
        MPU6050.h
        MPU6050Packet.h
        MPU6050Process.c
        MPU6050Process.h
)

target_compile_options(F1C200sMPU6050 PRIVATE
        -mcpu=arm926ej-s
        -marm
        -mfloat-abi=soft
        -Wall
        -Wextra
)