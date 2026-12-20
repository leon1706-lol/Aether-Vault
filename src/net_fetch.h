// Parallel download of objects into `.av/objects`, shared by the native launcher and `Repo.fetch()`.
#pragma once

#include <set>
#include <string>
#include <vector>

#include "net_http.h"

namespace av::net {

// Each object goes to `<hash>.part`, is verified and only then renamed. Throws std::runtime_error; the objects that
// arrived stay. `objects_dir` is UTF-8. `tiny` names objects of at most 1 MiB: 16 or more of them are asked for in
// batches of 256, as client.download_objects_batch does.
void download_objects(const Url &url, const Headers &headers, int timeout_seconds, const std::string &objects_dir,
                      const std::vector<std::string> &hashes, const std::set<std::string> &tiny = {});

}  // namespace av::net
