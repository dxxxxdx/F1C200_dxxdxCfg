#include <stdint.h>
#include <stdio.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <linux/i2c.h>
#include <linux/i2c-dev.h>
#include "MPU6050.h"
#include "MPU6050Packet.h"
#include "MPU6050Process.h"

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/types.h>
#include <sys/wait.h>

#define MPU6050_DEVICE_PATH          "/dev/i2c-0"
#define MPU6050_SAMPLE_INTERVAL_US   70000U

static int Main_ReadFull(
    int fd,
    void *buffer,
    size_t length)
{
    uint8_t *position = buffer;
    size_t remaining = length;

    while (remaining > 0U) {
        ssize_t received = read(
            fd,
            position,
            remaining);

        if (received > 0) {
            position += received;
            remaining -= (size_t)received;
            continue;
        }

        if (received == 0) {
            return 0;
        }

        if (errno == EINTR) {
            continue;
        }

        return -1;
    }

    return 1;
}

static void Main_PrintPacket(
    const MPU6050Packet *packet)
{
    const MPU6050Sample *sample =
        &packet->sample;

    float temperatureCelsius =
        ((float)sample->temperature / 340.0F) +
        36.53F;

    printf(
        "\033[2K\r"
        "seq=%5u  "
        "accel=[%6d %6d %6d]  "
        "gyro=[%6d %6d %6d]  "
        "temp=%6.2f C",
        (unsigned int)packet->sequence,
        (int)sample->accelX,
        (int)sample->accelY,
        (int)sample->accelZ,
        (int)sample->gyroX,
        (int)sample->gyroY,
        (int)sample->gyroZ,
        (double)temperatureCelsius);

    fflush(stdout);
}

int main(void)
{
    int packetPipe[2];

    if (pipe(packetPipe) < 0) {
        perror("pipe");
        return EXIT_FAILURE;
    }

    pid_t collectionProcessId = fork();

    if (collectionProcessId < 0) {
        perror("fork");

        close(packetPipe[0]);
        close(packetPipe[1]);

        return EXIT_FAILURE;
    }

    if (collectionProcessId == 0) {
        /*
         * 采集子进程只写 pipe。
         */
        close(packetPipe[0]);

        MPU6050Process process = {
            .devicePath =
                MPU6050_DEVICE_PATH,

            .packetOutputFd =
                packetPipe[1],

            .sampleIntervalUs =
                MPU6050_SAMPLE_INTERVAL_US,

            .address =
                MPU6050_ADDRESS_DEFAULT,
        };

        int result =
            MPU6050Process_Run(&process);

        close(packetPipe[1]);

        _exit(
            result == 0
                ? EXIT_SUCCESS
                : EXIT_FAILURE);
    }

    /*
     * 父进程只读 pipe。
     */
    close(packetPipe[1]);

    for (;;) {
        MPU6050Packet packet;

        int result = Main_ReadFull(
            packetPipe[0],
            &packet,
            sizeof(packet));

        if (result == 1) {
            Main_PrintPacket(&packet);
            continue;
        }

        if (result < 0) {
            perror("\nread packet");
        }

        break;
    }

    close(packetPipe[0]);

    int collectionStatus;
    waitpid(
        collectionProcessId,
        &collectionStatus,
        0);

    putchar('\n');

    if (!WIFEXITED(collectionStatus) ||
        WEXITSTATUS(collectionStatus) != EXIT_SUCCESS) {
        fprintf(
            stderr,
            "MPU6050 collection process failed\n");

        return EXIT_FAILURE;
    }

    return EXIT_SUCCESS;
}