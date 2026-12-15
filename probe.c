#include <sys/neutrino.h>

#ifndef __QNXNTO__
#error This probe requires the QNX Neutrino compiler target
#endif

int main(void) {
    int channel = ChannelCreate(0);
    if (channel == -1) {
        return 1;
    }
    return ChannelDestroy(channel) == -1;
}
