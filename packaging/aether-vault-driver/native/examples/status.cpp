// Prints the current mounts, or why there are none to ask for.
#include <cstdio>

#include "av_driver.hpp"

int main() {
    try {
        av::Driver driver;
        std::puts(driver.status().c_str());
    } catch (const av::DriverError &error) {
        std::fprintf(stderr, "%s\n", error.what());
        return error.code();
    }
    return 0;
}
