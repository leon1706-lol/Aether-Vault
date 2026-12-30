// libFuzzer harness for the C client's frame decoding: any body is an answer, a refusal or an exception; only a signed one
// has its payload read.
#include <cstdint>
#include <cstdlib>
#include <string>

#include "../../packaging/aether-vault-driver/native/src/ipc_frame.h"

extern "C" int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    const std::string input(reinterpret_cast<const char *>(data), size), secret(32, 'k');
    if (input.size() >= 4) avframe::from_big_endian(input.substr(0, 4));
    try {  // bytes as they would arrive: the fuzzer cannot forge the signature
        if (avframe::read_answer(input, secret, 7).signed_ok) std::abort();
    } catch (const std::exception &) {
    }
    try {  // the same bytes signed as the runtime would, to reach the payload
        const nlohmann::json answer = {{"id", 7}, {"ok", true}, {"text", input},
                                       {"mac", avframe::hmac_hex(secret, "7\n1\n" + input)}};
        if (!avframe::read_answer(answer.dump(), secret, 7).signed_ok) std::abort();
    } catch (const std::exception &) {  // not UTF-8, or not JSON inside
    }
    return 0;
}
