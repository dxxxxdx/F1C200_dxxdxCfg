#include "MPU6050.h"

#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/ioctl.h>

#include <linux/i2c.h>
#include <linux/i2c-dev.h>

static int MPU6050_ReadRegisters(
    MPU6050 *self,
    uint8_t registerAddress,
    uint8_t *buffer,
    uint16_t length)
{
    struct i2c_msg messages[2] = {
        {
            .addr  = self->address,
            .flags = 0U,
            .len   = 1U,
            .buf   = &registerAddress,
        },
        {
            .addr  = self->address,
            .flags = I2C_M_RD,
            .len   = length,
            .buf   = buffer,
        },
    };

    struct i2c_rdwr_ioctl_data transaction = {
        .msgs  = messages,
        .nmsgs = 2U,
    };

    if (ioctl(
            self->fd,
            I2C_RDWR,
            &transaction) < 0) {
        return -1;
    }

    return 0;
}

static int MPU6050_WriteRegister(
    MPU6050 *self,
    uint8_t registerAddress,
    uint8_t value)
{
    uint8_t data[2] = {
        registerAddress,
        value,
    };

    struct i2c_msg message = {
        .addr  = self->address,
        .flags = 0U,
        .len   = sizeof(data),
        .buf   = data,
    };

    struct i2c_rdwr_ioctl_data transaction = {
        .msgs  = &message,
        .nmsgs = 1U,
    };

    if (ioctl(
            self->fd,
            I2C_RDWR,
            &transaction) < 0) {
        return -1;
    }

    return 0;
}

int MPU6050_Open(
    MPU6050 *self,
    const char *devicePath,
    uint8_t address)
{
    uint8_t identity;

    self->fd = -1;
    self->nextSequence = 0U;
    self->address = address;
    self->status = MPU6050_STATUS_CLOSED;

    self->fd = open(
        devicePath,
        O_RDWR);

    if (self->fd < 0) {
        self->status =
            MPU6050_STATUS_IO_ERROR;

        return -1;
    }

    if (MPU6050_ReadRegisters(
            self,
            MPU6050_REG_WHO_AM_I,
            &identity,
            1U) < 0) {
        int savedError = errno;

        close(self->fd);
        self->fd = -1;
        self->status =
            MPU6050_STATUS_IO_ERROR;

        errno = savedError;
        return -1;
    }

    if (identity != MPU6050_WHO_AM_I_VALUE) {
        close(self->fd);

        self->fd = -1;
        self->status =
            MPU6050_STATUS_ID_ERROR;

        errno = ENODEV;
        return -1;
    }

    /*
     * 清除 SLEEP，并使用 X 轴陀螺仪作为时钟源。
     */
    if (MPU6050_WriteRegister(
            self,
            MPU6050_REG_PWR_MGMT_1,
            MPU6050_PWR1_CLOCK_X_GYRO) < 0) {
        int savedError = errno;

        close(self->fd);
        self->fd = -1;
        self->status =
            MPU6050_STATUS_IO_ERROR;

        errno = savedError;
        return -1;
    }

    /*
     * MPU6050 唤醒后等待稳定。
     */
    usleep(100000U);

    self->status =
        MPU6050_STATUS_READY;

    return 0;
}

void MPU6050_Close(
    MPU6050 *self)
{
    if (self->fd >= 0) {
        close(self->fd);
    }

    self->fd = -1;
    self->status =
        MPU6050_STATUS_CLOSED;
}

static int16_t MPU6050_DecodeInt16(
    uint8_t high,
    uint8_t low)
{
    return (int16_t)(
        ((uint16_t)high << 8U) |
        (uint16_t)low);
}


int MPU6050_ReadPacket(
    MPU6050 *self,
    MPU6050Packet *packet)
{
    uint8_t raw[
        MPU6050_SAMPLE_RAW_SIZE];

    if (MPU6050_ReadRegisters(
            self,
            MPU6050_REG_ACCEL_XOUT_H,
            raw,
            sizeof(raw)) < 0) {
        self->status =
            MPU6050_STATUS_IO_ERROR;

        return -1;
            }

    packet->sample.accelX =
        MPU6050_DecodeInt16(raw[0], raw[1]);

    packet->sample.accelY =
        MPU6050_DecodeInt16(raw[2], raw[3]);

    packet->sample.accelZ =
        MPU6050_DecodeInt16(raw[4], raw[5]);

    packet->sample.temperature =
        MPU6050_DecodeInt16(raw[6], raw[7]);

    packet->sample.gyroX =
        MPU6050_DecodeInt16(raw[8], raw[9]);

    packet->sample.gyroY =
        MPU6050_DecodeInt16(raw[10], raw[11]);

    packet->sample.gyroZ =
        MPU6050_DecodeInt16(raw[12], raw[13]);

    packet->sequence =
        self->nextSequence++;

    return 0;
}