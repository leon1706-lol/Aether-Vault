// C++ face of av_driver.h: a handle that closes itself and failures as exceptions.
#pragma once
#include <memory>
#include <stdexcept>
#include <string>

#include "av_driver.h"

namespace av {

class DriverError : public std::runtime_error {
public:
    DriverError(int code, const std::string &message) : std::runtime_error(message), code_(code) {}
    int code() const noexcept { return code_; }

private:
    int code_;
};

class Driver {
public:
    Driver() : handle_(nullptr, av_driver_close) {
        av_driver *raw = nullptr;
        const int code = av_driver_open(&raw);
        if (code != AV_DRIVER_OK) throw DriverError(code, av_driver_last_error(nullptr));
        handle_.reset(raw);
    }

    void mount(const std::string &repo, const std::string &path, const std::string &ref = "HEAD",
               const std::string &mode = "read-only") {
        check(av_driver_mount(handle_.get(), repo.c_str(), ref.c_str(), path.c_str(), mode.c_str()));
    }

    void unmount(const std::string &target, bool discard = false) {
        check(av_driver_unmount(handle_.get(), target.c_str(), discard ? 1 : 0));
    }

    // The mounts as JSON.
    std::string status() {
        size_t needed = 0;
        std::string out;
        for (int attempt = 0; attempt < 4; ++attempt) {  // mounts may be added between the two calls
            out.resize(needed ? needed : 4096);
            const int code = av_driver_status(handle_.get(), &out[0], out.size(), &needed);
            if (code == AV_DRIVER_OK) return std::string(out.c_str());
            if (needed <= out.size()) check(code);
        }
        throw DriverError(AV_DRIVER_ERR_VALIDATION, "the list of mounts kept growing");
    }

private:
    void check(int code) {
        if (code != AV_DRIVER_OK) throw DriverError(code, av_driver_last_error(handle_.get()));
    }

    std::unique_ptr<av_driver, void (*)(av_driver *)> handle_;
};

}  // namespace av
