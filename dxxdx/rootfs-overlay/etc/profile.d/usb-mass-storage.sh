#!/bin/sh

# /etc/profile.d files are sourced on every login.  /run is recreated at
# boot, so this marker makes the gadget setup run only once per boot.
USB_GADGET_MARKER="/run/usb-mass-storage.started"
USB_GADGET_DIRECTORY="/var/lib/usb-gadget"
USB_GADGET_IMAGE="${USB_GADGET_DIRECTORY}/usb-share.img"
USB_GADGET_IMAGE_SIZE_MB="8"

if [ ! -e "${USB_GADGET_MARKER}" ]; then
    if [ -n "$(ls /sys/class/udc 2>/dev/null)" ]; then
        mkdir -p "${USB_GADGET_DIRECTORY}"

        if [ ! -f "${USB_GADGET_IMAGE}" ]; then
            echo "usb-mass-storage: creating ${USB_GADGET_IMAGE_SIZE_MB} MiB backing file"

            dd if=/dev/zero \
                of="${USB_GADGET_IMAGE}" \
                bs=1M \
                count="${USB_GADGET_IMAGE_SIZE_MB}" \
                2>/dev/null

            sync
        fi

        if modprobe g_mass_storage \
            file="${USB_GADGET_IMAGE}" \
            removable=1 \
            ro=0; then
            : > "${USB_GADGET_MARKER}"
            echo "usb-mass-storage: ${USB_GADGET_IMAGE} exported"
        else
            echo "usb-mass-storage: failed to load g_mass_storage"
        fi
    else
        echo "usb-mass-storage: no UDC available"
    fi
fi

unset USB_GADGET_MARKER
unset USB_GADGET_DIRECTORY
unset USB_GADGET_IMAGE
unset USB_GADGET_IMAGE_SIZE_MB
