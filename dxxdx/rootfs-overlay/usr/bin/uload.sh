#!/bin/sh

USB_SHARE_IMAGE="/var/lib/usb-gadget/usb-share.img"
USB_SHARE_MOUNT="/mnt/usb-share"

if [ ! -f "${USB_SHARE_IMAGE}" ]; then
    echo "uload: backing image not found: ${USB_SHARE_IMAGE}"
    exit 1
fi

if grep -q " ${USB_SHARE_MOUNT} " /proc/mounts; then
    echo "uload: already mounted at ${USB_SHARE_MOUNT}"
    exit 0
fi

echo "uload: make sure the host has ejected FILETRANS"
sync

if grep -q '^g_mass_storage ' /proc/modules; then
    if ! modprobe -r g_mass_storage; then
        echo "uload: failed to stop g_mass_storage"
        exit 1
    fi
fi

mkdir -p "${USB_SHARE_MOUNT}"

if ! mount \
    -t msdos \
    -o loop,ro \
    "${USB_SHARE_IMAGE}" \
    "${USB_SHARE_MOUNT}"; then
    echo "uload: failed to mount backing image"
    exit 1
fi

echo "uload: mounted read-only at ${USB_SHARE_MOUNT}"
ls -lah "${USB_SHARE_MOUNT}"
echo "uload: run: cd ${USB_SHARE_MOUNT}"

exit 0
