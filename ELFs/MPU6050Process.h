//
// Created by dxxdx on 2026/8/12.
//

#ifndef F1C200SMPU6050_MPU6050_PROCESS_H
#define F1C200SMPU6050_MPU6050_PROCESS_H

#include <stdint.h>

typedef struct MPU6050Process
{
    const char *devicePath;

    int packetOutputFd;

    uint32_t sampleIntervalUs;
    uint8_t address;
} MPU6050Process;

/*
 * 阻塞运行采集循环。
 *
 * 成功遇到管道关闭返回 0；
 * 设备或管道出错返回 -1。
 *
 * 本函数不负责 fork。
 */
int MPU6050Process_Run(
    const MPU6050Process *self);

#endif
