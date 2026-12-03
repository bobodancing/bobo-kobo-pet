/* Authenticate the paired Windows service before native reads after a network change. */
#define _POSIX_C_SOURCE 200809L
#include "reconnect.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define DISCOVERY_PORT 8794
#define SEARCH_WAIT_MS 750
#define SEARCH_INTERVAL_MS 4000
#define OFFER_LIFETIME_MS 12000
#define HEADER "X-Bobo-Proof: "

extern void bobo_sha256(const void *message, size_t length, unsigned char output[32]);
extern void bobo_hmac(const void *message, size_t length, const unsigned char key[32], unsigned char output[32]);
extern bool bobo_secure_equal(const unsigned char first[32], const unsigned char second[32]);

static struct {
    int loaded, enabled, usable, socket, key_ok;
    unsigned char key[32];
    char challenge[33], epoch[33];
    char hint_path[PATH_MAX];
    struct in_addr last;
    struct sockaddr_in endpoint;
    int64_t expires, next_search;
} peer = {.socket = -1};

static int64_t clock_ms(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) < 0)
        return 0;
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static int local_ipv4(struct in_addr address)
{
    uint32_t ip = ntohl(address.s_addr);
    return ip >> 24 == 10 || ip >> 20 == 0xac1 || ip >> 16 == 0xc0a8;
}

static void hex_encode(const unsigned char *bytes, size_t length, char *out)
{
    const char *alphabet = "0123456789abcdef";
    for (size_t i = 0; i < length; ++i) {
        out[i * 2] = alphabet[bytes[i] >> 4];
        out[i * 2 + 1] = alphabet[bytes[i] & 15];
    }
    out[length * 2] = '\0';
}

static int hex_decode(const char *text, size_t length, unsigned char *out)
{
    for (size_t i = 0; i < length; ++i) {
        unsigned char pair = 0;
        for (int j = 0; j < 2; ++j) {
            unsigned char value = text[i * 2 + j];
            if (value >= '0' && value <= '9')
                value -= '0';
            else if (value >= 'a' && value <= 'f')
                value -= 'a' - 10;
            else
                return -1;
            pair = (unsigned char)((pair << 4) | value);
        }
        out[i] = pair;
    }
    return 0;
}

static int fresh_nonce(char output[33])
{
    int fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return -1;
    unsigned char raw[16];
    size_t used = 0;
    while (used < sizeof raw) {
        ssize_t count = read(fd, raw + used, sizeof raw - used);
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0)
            break;
        used += (size_t)count;
    }
    close(fd);
    if (used != sizeof raw)
        return -1;
    hex_encode(raw, sizeof raw, output);
    return 0;
}

int kobo_reconnect_enabled(const char *directory)
{
    if (peer.loaded)
        return peer.enabled;
    peer.loaded = 1;
    char path[PATH_MAX];
    int length = snprintf(path, sizeof path, "%s/reconnect.kdp", directory);
    if (length < 0 || (size_t)length >= sizeof path)
        return peer.enabled = 1;
    FILE *file = fopen(path, "r");
    if (!file)
        return peer.enabled = errno != ENOENT;
    peer.enabled = 1;
    char line[80] = {0};
    size_t used = fread(line, 1, sizeof line, file);
    const char prefix[] = "BOBOKOBO1 ";
    if (used == sizeof prefix - 1 + 65 && !memcmp(line, prefix, sizeof prefix - 1) &&
        line[used - 1] == '\n' && !hex_decode(line + sizeof prefix - 1, 32, peer.key))
        peer.key_ok = 1;
    fclose(file);
    length = snprintf(peer.hint_path, sizeof peer.hint_path, "%s/reconnect-ip.kdp", directory);
    if (length < 0 || (size_t)length >= sizeof peer.hint_path)
        peer.hint_path[0] = '\0';
    file = peer.key_ok && *peer.hint_path ? fopen(peer.hint_path, "r") : NULL;
    if (file) {
        char ip[INET_ADDRSTRLEN + 1] = {0};
        struct in_addr saved;
        size_t size = fread(ip, 1, sizeof ip - 1, file);
        if (size > 1 && ip[size - 1] == '\n' && !memchr(ip, '\0', size) && fgetc(file) == EOF) {
            ip[size - 1] = '\0';
            if (inet_pton(AF_INET, ip, &saved) == 1 && local_ipv4(saved))
                peer.last = saved;
        }
        fclose(file);
    }
    return 1;
}

static void remember_endpoint(void)
{
    struct in_addr address = peer.endpoint.sin_addr;
    if (!*peer.hint_path || address.s_addr == peer.last.s_addr)
        return;
    char ip[INET_ADDRSTRLEN], temporary[PATH_MAX];
    int length = snprintf(temporary, sizeof temporary, "%s.XXXXXX", peer.hint_path);
    if (length < 0 || (size_t)length >= sizeof temporary || !inet_ntop(AF_INET, &address, ip, sizeof ip))
        return;
    int fd = mkstemp(temporary);
    if (fd < 0)
        return;
    FILE *file = fdopen(fd, "w");
    if (file) {
        int wrote = fprintf(file, "%s\n", ip) > 0;
        if (fclose(file) == 0 && wrote && rename(temporary, peer.hint_path) == 0)
            peer.last = address;
    } else {
        close(fd);
    }
    unlink(temporary);
}

static void close_search(void)
{
    if (peer.socket >= 0)
        close(peer.socket);
    peer.socket = -1;
}

int kobo_reconnect_active(void)
{
    return peer.enabled;
}

void kobo_reconnect_retry(void)
{
    peer.usable = 0;
    peer.next_search = 0;
    close_search();
}

static void send_probe(int fd, struct in_addr address, const char *message, size_t length)
{
    struct sockaddr_in target = {.sin_family = AF_INET, .sin_port = htons(DISCOVERY_PORT), .sin_addr = address};
    sendto(fd, message, length, MSG_DONTWAIT, (void *)&target, sizeof target);
}

static void start_search(struct in_addr hint, int64_t now)
{
    peer.next_search = now + SEARCH_INTERVAL_MS;
    if (fresh_nonce(peer.challenge) < 0)
        return;
    char message[108], input[48], mac[65];
    unsigned char digest[32];
    int length = snprintf(input, sizeof input, "discover %s", peer.challenge);
    bobo_hmac(input, (size_t)length, peer.key, digest);
    hex_encode(digest, sizeof digest, mac);
    length = snprintf(message, sizeof message, "BOBOKOBO1 %s %s", peer.challenge, mac);
    int fd = socket(AF_INET, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0), yes = 1;
    if (fd < 0)
        return;
    if (peer.endpoint.sin_addr.s_addr)
        send_probe(fd, peer.endpoint.sin_addr, message, (size_t)length);
    else if (local_ipv4(hint))
        send_probe(fd, hint, message, (size_t)length);
    if (!setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &yes, sizeof yes)) {
        struct in_addr broadcast = {.s_addr = htonl(INADDR_BROADCAST)};
        send_probe(fd, broadcast, message, (size_t)length);
    }
    peer.socket = fd;
    peer.expires = now + OFFER_LIFETIME_MS;
}

static int valid_offer(const char *wire, struct in_addr source)
{
    char nonce[33], epoch[33], ipv4[16], extra, signature[65], input[120];
    unsigned int port;
    unsigned char epoch_bytes[16], proved[32], expected[32];
    if (sscanf(wire, "BOBOKOBO1 %32[0-9a-f] %32[0-9a-f] %15[0-9.] %5u %64[0-9a-f]%c",
               nonce, epoch, ipv4, &port, signature, &extra) != 5 ||
        strcmp(nonce, peer.challenge) || strlen(epoch) != 32 || strlen(signature) != 64 ||
        !port || port > 65535 || !local_ipv4(source) ||
        hex_decode(epoch, sizeof epoch_bytes, epoch_bytes) || hex_decode(signature, sizeof proved, proved))
        return 0;
    struct in_addr address;
    if (inet_pton(AF_INET, ipv4, &address) != 1 || address.s_addr != source.s_addr)
        return 0;
    int length = snprintf(input, sizeof input, "offer %s %s %s %u", nonce, epoch, ipv4, port);
    bobo_hmac(input, (size_t)length, peer.key, expected);
    if (!bobo_secure_equal(proved, expected))
        return 0;
    peer.endpoint = (struct sockaddr_in){.sin_family = AF_INET, .sin_port = htons((unsigned short)port), .sin_addr = address};
    memcpy(peer.epoch, epoch, sizeof peer.epoch);
    peer.usable = 1;
    return 1;
}

static void take_offers(int64_t now, int wait)
{
    if (peer.socket < 0 || now >= peer.expires) {
        close_search();
        return;
    }
    struct pollfd reader = {.fd = peer.socket, .events = POLLIN};
    if (wait && poll(&reader, 1, SEARCH_WAIT_MS) != 1)
        return;
    for (int i = 0; i < 12; ++i) {
        char wire[192];
        struct sockaddr_in from = {0};
        socklen_t size = sizeof from;
        ssize_t count = recvfrom(peer.socket, wire, sizeof wire - 1, MSG_DONTWAIT | MSG_TRUNC,
                                 (void *)&from, &size);
        if (count <= 0)
            break;
        if (count >= (ssize_t)sizeof wire || size != sizeof from || from.sin_family != AF_INET ||
            memchr(wire, '\0', (size_t)count))
            continue;
        wire[count] = '\0';
        if (valid_offer(wire, from.sin_addr)) {
            close_search();
            return;
        }
    }
}

int kobo_reconnect_request(struct in_addr hint, const char *asset, const char *etag,
                           char *request, size_t capacity, struct sockaddr_in *target,
                           int wait_for_offer)
{
    if (!peer.key_ok)
        return -1;
    if (!peer.usable) {
        int64_t now = clock_ms();
        take_offers(now, 0);
        if (!peer.usable && now >= peer.next_search)
            close_search();
        if (!peer.usable && peer.socket < 0 && now >= peer.next_search)
            start_search(hint, now);
        if (!peer.usable)
            take_offers(now, wait_for_offer);
    }
    if (!peer.usable)
        return -1;
    char host[INET_ADDRSTRLEN + 6], path[160], nonce[33], message[368], signature[65];
    unsigned char digest[32];
    char ipv4[INET_ADDRSTRLEN];
    if (fresh_nonce(nonce) < 0 || !inet_ntop(AF_INET, &peer.endpoint.sin_addr, ipv4, sizeof ipv4))
        return -1;
    snprintf(host, sizeof host, "%s:%u", ipv4, ntohs(peer.endpoint.sin_port));
    int length = snprintf(path, sizeof path, "/_bobo/kobo/%s", asset);
    if (length <= 0 || (size_t)length >= sizeof path)
        return -1;
    length = snprintf(message, sizeof message, "request %s\n%s\n%s\n%s\n%s", nonce, peer.epoch, host, etag, path);
    if (length <= 0 || (size_t)length >= sizeof message)
        return -1;
    bobo_hmac(message, (size_t)length, peer.key, digest);
    hex_encode(digest, sizeof digest, signature);
    length = snprintf(request, capacity, "GET %s HTTP/1.0\r\nHost: %s\r\nIf-None-Match: %s\r\n"
                      HEADER "%s %s %s\r\nConnection: close\r\n\r\n",
                      path, host, etag, nonce, peer.epoch, signature);
    if (length <= 0 || (size_t)length >= capacity)
        return -1;
    *target = peer.endpoint;
    return 0;
}

static const char *request_proof(const char *request)
{
    const char *proof = strstr(request, "\r\n" HEADER);
    return proof ? proof + sizeof("\r\n" HEADER) - 1 : NULL;
}

int kobo_reconnect_reply(const char *request, const char *reply, size_t size)
{
    const char *nonce = request_proof(request);
    if (!nonce)
        return !peer.enabled;
    int status;
    const char *end = strstr(reply, "\r\n\r\n");
    const char *begin = strstr(reply, "\r\n");
    const char *signature = strstr(reply, "\r\n" HEADER);
    if (!end || !begin || !signature || begin >= signature || signature >= end ||
        signature + sizeof("\r\n" HEADER) - 1 + 64 != end ||
        sscanf(reply, "HTTP/%*s %d", &status) != 1 ||
        (size_t)(end + 4 - reply) > size)
        return 0;
    unsigned char proved[32], expected[32], checksum[32];
    if (hex_decode(signature + sizeof("\r\n" HEADER) - 1, sizeof proved, proved))
        return 0;
    const char *body = end + 4;
    bobo_sha256(body, size - (size_t)(body - reply), checksum);
    char hash[65], message[2160];
    hex_encode(checksum, sizeof checksum, hash);
    int length = snprintf(message, sizeof message, "reply %.32s %d\n%.*s%s", nonce, status,
                          (int)(signature - begin), begin + 2, hash);
    if (length <= 0 || (size_t)length >= sizeof message)
        return 0;
    bobo_hmac(message, (size_t)length, peer.key, expected);
    int valid = bobo_secure_equal(proved, expected);
    if (valid && (status == 200 || status == 304) && !memcmp(nonce + 33, peer.epoch, 32))
        remember_endpoint();
    return valid;
}

void kobo_reconnect_failed(const char *request)
{
    const char *nonce = request_proof(request);
    if (nonce && !memcmp(nonce + 33, peer.epoch, 32))
        peer.usable = 0;
}
