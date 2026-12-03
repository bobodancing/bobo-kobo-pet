/* Exercise the actual C validators on Windows through WASI, without opening LAN sockets. */
#define _POSIX_C_SOURCE 200809L
#ifdef NDEBUG
#error Native reconnect validation requires assertions
#endif
#include <assert.h>
#include <fcntl.h>
#include <string.h>
#include <sys/socket.h>

static int test_mkstemp(char *name)
{
    memcpy(name + strlen(name) - 6, "sim001", 6);
    return open(name, O_CREAT | O_EXCL | O_WRONLY, 0600);
}

#define SO_BROADCAST 6
#define MSG_DONTWAIT 64
#define sendto(...) (-1)
#define recvfrom(...) ((ssize_t)-1)
#define socket(...) (-1)
#define setsockopt(...) (-1)
#define mkstemp test_mkstemp
#include "../reconnect.c"

static void signature(const char *message, char out[65])
{
    unsigned char digest[32];
    bobo_hmac(message, strlen(message), peer.key, digest);
    hex_encode(digest, sizeof digest, out);
}

int main(void)
{
    const char nonce[] = "11111111111111111111111111111111";
    const char epoch[] = "22222222222222222222222222222222";
    for (unsigned i = 0; i < sizeof peer.key; ++i)
        peer.key[i] = (unsigned char)i;
    memcpy(peer.challenge, nonce, sizeof nonce);
    peer.enabled = peer.key_ok = 1;

    struct in_addr address, other;
    assert(inet_pton(AF_INET, "192.168.110.213", &address) == 1);
    assert(inet_pton(AF_INET, "192.168.110.214", &other) == 1);
    char fields[100], wire[192], mac[65], input[160];
    snprintf(fields, sizeof fields, "%s %s 192.168.110.213 18787", nonce, epoch);
    snprintf(input, sizeof input, "offer %s", fields);
    signature(input, mac);
    snprintf(wire, sizeof wire, "BOBOKOBO1 %s %s", fields, mac);
    assert(!valid_offer(wire, other));
    wire[10] = '3';
    assert(!valid_offer(wire, address));
    wire[10] = '1';
    size_t end = strlen(wire) - 1;
    char original = wire[end];
    wire[end] = original == 'a' ? 'b' : 'a';
    assert(!valid_offer(wire, address));
    wire[end] = original;
    assert(valid_offer(wire, address));
    assert(peer.usable && ntohs(peer.endpoint.sin_port) == 18787);
    assert(peer.endpoint.sin_addr.s_addr == address.s_addr);

    /* Cross-language fixture using the same literal wire layout as server.py. */
    const char headers[] = "Server: KindleCodexPanel\r\nDate: sample\r\nContent-Length: 6\r\n";
    const char body[] = "zh-TW\n";
    char payload[256], reply[512], request[180], body_hash[65];
    unsigned char digest[32];
    bobo_sha256(body, strlen(body), digest);
    hex_encode(digest, sizeof digest, body_hash);
    snprintf(payload, sizeof payload, "reply %s 200\n%s%s", nonce, headers, body_hash);
    signature(payload, mac);
    snprintf(request, sizeof request, "GET /_bobo/kobo/language.txt HTTP/1.0\r\nX-Bobo-Proof: %s %s example\r\n\r\n", nonce, epoch);
    snprintf(peer.hint_path, sizeof peer.hint_path, "/profile/reconnect-ip.kdp");
    snprintf(reply, sizeof reply, "HTTP/1.0 200 OK\r\n%sX-Bobo-Proof: %s\r\n\r\n%s", headers, mac, body);
    assert(kobo_reconnect_reply(request, reply, strlen(reply)));
    assert(peer.last.s_addr == address.s_addr);
    assert(access(peer.hint_path, F_OK) == 0);

    char *at = strstr(reply, "sample");
    at[0] = 't';
    assert(!kobo_reconnect_reply(request, reply, strlen(reply)));
    at[0] = 's';
    reply[strlen(reply) - 1] = 'x';
    assert(!kobo_reconnect_reply(request, reply, strlen(reply)));
    assert(!kobo_reconnect_reply("GET /legacy\r\n\r\n", reply, strlen(reply)));
    kobo_reconnect_failed(request);
    assert(!peer.usable);
    puts("Native offer validation, HTTP tamper rejection and cached IP passed.");
}
