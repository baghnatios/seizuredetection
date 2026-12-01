#pragma once
#include <map>
#include <string>
#include <vector>
#include <cstdint>
#include <cstring>
#include <cassert>
inline constexpr int DEDICATED_SPI=0, O_RDONLY=1, O_WRONLY=2, O_CREAT=4, O_EXCL=8;
#define SD_SCK_MHZ(x) x
struct SdSpiConfig {template<class T> SdSpiConfig(int,int,int,T*) {}};
inline std::map<std::string,std::string> files;
inline bool mountOK=true, writeOK=true, syncOK=true, closeOK=true;
struct SdFs {
    bool begin(const SdSpiConfig &) { return mountOK; }
    bool exists(const char *name) { return files.count(name); }
};
struct FsFile {
    bool open(const char *name, int flags) {
        if (!name_.empty()) return false;
        if (!strcmp(name,"/")) {
            for (auto &entry:files) children_.push_back(entry.first);
        } else if ((flags&O_EXCL) && !files.try_emplace(name).second) return false;
        name_ = name;
        return true;
    }
    bool openNext(FsFile *root, int flags) {
        if (root->index_ == root->children_.size()) return false;
        return open(root->children_[root->index_++].c_str(),flags);
    }
    size_t getName(char *out, size_t n) {
        if (name_.size()+1 > n) return 0;
        memcpy(out,name_.c_str(),name_.size()+1);
        return name_.size();
    }
    size_t write(const uint8_t *p, size_t n) {
        if (!writeOK || !isOpen()) return 0;
        files.at(name_).append(reinterpret_cast<const char *>(p),n);
        return n;
    }
    bool sync() { return syncOK && isOpen(); }
    bool isOpen() const { return !name_.empty(); }
    bool close() { name_.clear(); return closeOK; }
private:
    std::string name_;
    std::vector<std::string> children_;
    size_t index_ = 0;
};
