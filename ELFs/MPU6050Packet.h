#ifndef F1C200SMPU6050_MPU6050_PACKET_H
#define F1C200SMPU6050_MPU6050_PACKET_H

#include <stdint.h>

typedef struct MPU6050Sample
{
    int16_t accelX;
    int16_t accelY;
    int16_t accelZ;

    int16_t temperature;

    int16_t gyroX;
    int16_t gyroY;
    int16_t gyroZ;
} MPU6050Sample;

typedef struct MPU6050Packet
{
    MPU6050Sample sample;
    uint16_t sequence;
} MPU6050Packet;

_Static_assert(
    sizeof(MPU6050Sample) == 14U,
    "MPU6050Sample must be 14 bytes");

_Static_assert(
    sizeof(MPU6050Packet) == 16U,
    "MPU6050Packet must be 16 bytes");

#endif