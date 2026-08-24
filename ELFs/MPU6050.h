#ifndef F1C200SMPU6050_MPU6050_H
#define F1C200SMPU6050_MPU6050_H

#include <stdint.h>
#include "MPU6050Packet.h"


#define MPU6050_ADDRESS_AD0_LOW          0x68U
#define MPU6050_ADDRESS_AD0_HIGH         0x69U
#define MPU6050_ADDRESS_DEFAULT          \
MPU6050_ADDRESS_AD0_LOW

#define MPU6050_WHO_AM_I_VALUE           0x68U

#define MPU6050_REG_ACCEL_XOUT_H         0x3BU
#define MPU6050_REG_PWR_MGMT_1           0x6BU
#define MPU6050_REG_WHO_AM_I             0x75U

#define MPU6050_SAMPLE_RAW_SIZE          14U

#define MPU6050_STATUS_CLOSED            0U
#define MPU6050_STATUS_READY             1U
#define MPU6050_STATUS_IO_ERROR          2U
#define MPU6050_STATUS_ID_ERROR          3U
#define MPU6050_PWR1_CLOCK_X_GYRO        0x01U
typedef struct MPU6050
{
    int fd;

    uint16_t nextSequence;

    uint8_t address;
    uint8_t status;
} MPU6050;

int MPU6050_Open(
    MPU6050 *self,
    const char *devicePath,
    uint8_t address);

void MPU6050_Close(
    MPU6050 *self);

/*
 * 一次读取完整的 14 字节传感器数据，
 * 转换字节序并直接填入 packet。
 *
 * 只有读取成功才递增序列号。
 */
int MPU6050_ReadPacket(
    MPU6050 *self,
    MPU6050Packet *packet);

#endif