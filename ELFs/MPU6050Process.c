//
// Created by dxxdx on 2026/8/12.
//
#include "MPU6050Process.h"

#include "MPU6050.h"
#include "MPU6050Packet.h"

#include <errno.h>
#include <stdint.h>
#include <unistd.h>

static int MPU6050Process_WriteFull(
    int fd,
    const void *buffer,
    size_t length)
{
    const uint8_t *position = buffer;
    size_t remaining = length;

    while (remaining > 0U) {
        ssize_t written = write(
            fd,
            position,
            remaining);

        if (written > 0) {
            position += written;
            remaining -= (size_t)written;
            continue;
        }

        if ((written < 0) &&
            (errno == EINTR)) {
            continue;
            }

        return -1;
    }

    return 0;
}

int MPU6050Process_Run(
    const MPU6050Process *self)
{
    MPU6050 device = {
        .fd           = -1,
        .nextSequence = 0U,
        .address      = self->address,
        .status       = MPU6050_STATUS_CLOSED,
    };

    if (MPU6050_Open(
            &device,
            self->devicePath,
            self->address) < 0) {
        return -1;
            }

    for (;;) {
        MPU6050Packet packet;

        if (MPU6050_ReadPacket(
                &device,
                &packet) < 0) {
            MPU6050_Close(&device);
            return -1;
                }

        if (MPU6050Process_WriteFull(
                self->packetOutputFd,
                &packet,
                sizeof(packet)) < 0) {
            MPU6050_Close(&device);

            /*
             * 下游关闭管道属于正常停止。
             */
            if (errno == EPIPE) {
                return 0;
            }

            return -1;
                }

        usleep(self->sampleIntervalUs);
    }
}