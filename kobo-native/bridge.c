/* Loopback service for the Kobo-hosted pet panel. */
#define _POSIX_C_SOURCE 200809L

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <unistd.h>

#include "reconnect.h"

int fullscreen(const char *directory, int demo, pid_t nickel, pid_t watchdog);

#define APP_PORT 17874
#define MAX_STATUS 32768
#define LOOPBACK_UNAVAILABLE_EXIT 10

static const char marker[] = "KoboDeskPet\n";
static const char *app_dir = ".";
static int english;

int kobo_english(void)
{
    return english;
}

static const char *language_code(int use_english)
{
    return use_english ? "en" : "zh-TW";
}

static int send_all(int fd, const void *buffer, size_t length)
{
    const char *bytes = buffer;
    while (length) {
        ssize_t sent = send(fd, bytes, length, 0);
        if (sent <= 0)
            return -1;
        bytes += sent;
        length -= (size_t)sent;
    }
    return 0;
}

static void response_header(int fd, const char *status, const char *type, size_t size)
{
    char header[320];
    int length = snprintf(header, sizeof header,
        "HTTP/1.0 %s\r\nContent-Type: %s\r\nContent-Length: %zu\r\n"
        "Connection: close\r\nCache-Control: no-store\r\n"
        "X-Content-Type-Options: nosniff\r\n\r\n", status, type, size);
    send_all(fd, header, (size_t)length);
}

static void text_response(int fd, const char *status, const char *text)
{
    response_header(fd, status, "text/plain; charset=utf-8", strlen(text));
    send_all(fd, text, strlen(text));
}

static void limit_io(int fd)
{
    struct timeval timeout = {2, 0};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
}

static int connect_ipv4(struct in_addr address, unsigned port)
{
    struct sockaddr_in target = {0};
    target.sin_family = AF_INET;
    target.sin_addr = address;
    target.sin_port = htons((unsigned short)port);
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0)
        return -1;
    if (fcntl(fd, F_SETFL, O_NONBLOCK) < 0)
        goto failed;
    if (connect(fd, (void *)&target, sizeof target) < 0) {
        if (errno != EINPROGRESS)
            goto failed;
        struct pollfd pending = {fd, POLLOUT, 0};
        int error = 0;
        socklen_t size = sizeof error;
        if (poll(&pending, 1, 1500) != 1 ||
            getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &size) < 0 || error)
            goto failed;
    }
    if (fcntl(fd, F_SETFL, 0) < 0)
        goto failed;
    limit_io(fd);
    return fd;

failed:
    close(fd);
    return -1;
}

static int read_message(int fd, char *buffer, size_t size, int headers_only)
{
    size_t used = 0;
    while (used < size - 1) {
        ssize_t count = recv(fd, buffer + used, size - used - 1, 0);
        if (count < 0)
            return -1;
        if (count == 0)
            return (int)used;
        used += (size_t)count;
        buffer[used] = '\0';
        if (headers_only && strstr(buffer, "\r\n\r\n"))
            return (int)used;
    }
    return -1;
}

static int read_host(struct in_addr *address, unsigned *port, char token[5])
{
    char ip[16], extra;
    char path[PATH_MAX];
    int length = snprintf(path, sizeof path, "%s/host.conf", app_dir);
    if (length < 0 || (size_t)length >= sizeof path)
        return -1;
    FILE *config = fopen(path, "r");
    if (!config)
        return -1;
    int fields = fscanf(config, "%15[0-9.] %5u %4[0-9] %c", ip, port, token, &extra);
    fclose(config);
    if (fields != 3 || strlen(token) != 4 || !*port || *port > 65535 ||
        inet_pton(AF_INET, ip, address) != 1)
        return -1;
    unsigned long number = ntohl(address->s_addr);
    if ((number >> 24) == 10 || (number >> 20) == 0xac1 || (number >> 16) == 0xc0a8)
        return 0;
    return -1;
}

static int open_polled_frame(const char *asset, const char *etag, char *request, size_t capacity)
{
    struct in_addr address = {0};
    unsigned port;
    char token[5];
    int saved = read_host(&address, &port, token);
    struct sockaddr_in target = {0};
    *request = '\0';
    if (kobo_reconnect_enabled(app_dir)) {
        if (kobo_reconnect_request(address, asset, etag, request, capacity, &target, 0) < 0)
            return -1;
    } else {
        if (saved < 0)
            return -1;
        int length = snprintf(request, capacity,
            "GET /panel/%s/kobo/%s HTTP/1.0\r\nHost: %s:%u\r\n"
            "If-None-Match: %s\r\nConnection: close\r\n\r\n",
            token, asset, inet_ntoa(address), port, etag);
        if (length <= 0 || (size_t)length >= capacity)
            return -1;
        target = (struct sockaddr_in){.sin_family = AF_INET, .sin_port = htons((unsigned short)port), .sin_addr = address};
    }
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return -1;
    if (connect(fd, (void *)&target, sizeof target) == 0 || errno == EINPROGRESS)
        return fd;
    close(fd);
    kobo_reconnect_failed(request);
    return -1;
}

int open_boboview_frame(const char *etag, char *request, size_t capacity)
{
    return open_polled_frame(english ? "boboview.pbm?lang=en" : "boboview.pbm?lang=zh-TW",
                             etag, request, capacity);
}

int open_boboview_detail(int slot, const char *revision, const char *etag, char *request, size_t capacity)
{
    if (slot < 0 || slot >= 6 || strlen(revision) != 64 || strspn(revision, "0123456789abcdef") != 64)
        return -1;
    char asset[128];
    int length = snprintf(asset, sizeof asset, "boboview-detail.pbm?slot=%d&revision=%s&lang=%s",
                          slot, revision, english ? "en" : "zh-TW");
    return length > 0 && (size_t)length < sizeof asset ? open_polled_frame(asset, etag, request, capacity) : -1;
}

int open_desk_frame(int pet, const char *id, int page, int show_note,
                    const char *etag, char *request, size_t capacity)
{
    char asset[112];
    const char *name = pet ? "striped-mouse" : "rice-mouse";
    if (*id)
        snprintf(asset, sizeof asset, "frame.pbm?pet=%s&inline=2&note=%d&reply=%.16s&page=%d&lang=%s",
                 name, show_note, id, page, language_code(english));
    else
        snprintf(asset, sizeof asset, "frame.pbm?pet=%s&inline=2&note=0&lang=%s",
                 name, language_code(english));
    return open_polled_frame(asset, etag, request, capacity);
}

static const char *paired_body(const char *asset, char *reply, size_t capacity)
{
    struct in_addr address = {0};
    unsigned port;
    char token[5], request[KOBO_HTTP_REQUEST_BYTES];
    int saved = read_host(&address, &port, token);
    int length;
    if (kobo_reconnect_enabled(app_dir)) {
        struct sockaddr_in target;
        if (kobo_reconnect_request(address, asset, "", request, sizeof request, &target, 1) < 0)
            return NULL;
        address = target.sin_addr;
        port = ntohs(target.sin_port);
        length = (int)strlen(request);
    } else {
        if (saved < 0)
            return NULL;
        length = snprintf(request, sizeof request,
            "GET /panel/%s/kobo/%s HTTP/1.0\r\nHost: %s:%u\r\nConnection: close\r\n\r\n",
            token, asset, inet_ntoa(address), port);
    }
    int remote = connect_ipv4(address, port);
    if (remote < 0) {
        kobo_reconnect_failed(request);
        return NULL;
    }
    int count = -1;
    if (length > 0 && (size_t)length < sizeof request &&
        send_all(remote, request, (size_t)length) == 0)
        count = read_message(remote, reply, capacity, 0);
    close(remote);
    if (count <= 0 || !kobo_reconnect_reply(request, reply, (size_t)count)) {
        kobo_reconnect_failed(request);
        return NULL;
    }
    int status = 0;
    char *body = count > 0 ? strstr(reply, "\r\n\r\n") : NULL;
    return body && sscanf(reply, "HTTP/%*s %d", &status) == 1 && status == 200 ? body + 4 : NULL;
}

static int parse_locale(const char *value)
{
    if (value && strcmp(value, "en\n") == 0)
        return 1;
    if (value && strcmp(value, "zh-TW\n") == 0)
        return 0;
    return -1;
}

static int choose_locale(int save)
{
    char path[PATH_MAX], buffer[1024];
    int length = snprintf(path, sizeof path, "%s/language.kdp", app_dir);
    if (length < 0 || (size_t)length >= sizeof path)
        return 0;
    int saved = -1;
    FILE *file = fopen(path, "r");
    if (file) {
        size_t count = fread(buffer, 1, sizeof buffer - 1, file);
        buffer[count] = '\0';
        if (feof(file))
            saved = parse_locale(buffer);
        fclose(file);
    }
    int connected = parse_locale(paired_body("language.txt", buffer, sizeof buffer));
    if (connected < 0)
        return saved == 1;
    if (save && connected != saved) {
        char temp[PATH_MAX];
        length = snprintf(temp, sizeof temp, "%s.tmp", path);
        if (length > 0 && (size_t)length < sizeof temp && (file = fopen(temp, "w"))) {
            int written = fprintf(file, "%s\n", language_code(connected));
            if (fclose(file) != 0 || written < 0 || rename(temp, path) != 0)
                unlink(temp);
        }
    }
    return connected;
}

static void status_response(int fd, int use_english)
{
    char upstream[MAX_STATUS];
    const char *body = paired_body(use_english ? "status.json?lang=en" : "status.json?lang=zh-TW",
                                   upstream, sizeof upstream);
    if (!body) {
        text_response(fd, "503 Service Unavailable", "Windows status is unavailable.\n");
        return;
    }
    size_t size = strlen(body);
    response_header(fd, "200 OK", "application/json; charset=utf-8", size);
    send_all(fd, body, size);
}

static void serve_file(int fd, const char *name, const char *type)
{
    char path[PATH_MAX], buffer[4096];
    int length = snprintf(path, sizeof path, "%s/web/%s.kdp", app_dir, name);
    if (length < 0 || (size_t)length >= sizeof path) {
        text_response(fd, "404 Not Found", "Invalid asset path.\n");
        return;
    }
    FILE *file = fopen(path, "rb");
    if (!file) {
        text_response(fd, "404 Not Found", "Asset is missing.\n");
        return;
    }
    struct stat info;
    if (fstat(fileno(file), &info) == 0 && S_ISREG(info.st_mode) && info.st_size <= 524288) {
        response_header(fd, "200 OK", type, (size_t)info.st_size);
        size_t length;
        while ((length = fread(buffer, 1, sizeof buffer, file)) != 0)
            if (send_all(fd, buffer, length) < 0)
                break;
    } else {
        text_response(fd, "404 Not Found", "Invalid asset.\n");
    }
    fclose(file);
}

static int is_sprite(const char *path)
{
    char pet[33], file[45], extra;
    if (sscanf(path, "pets/%32[a-z0-9-]/%44[a-z0-9_.-]%c", pet, file, &extra) != 2)
        return 0;
    size_t length = strlen(file);
    return length > 4 && strcmp(pet, "rice-mouse") != 0 && !strchr(pet, '.') && !strstr(file, "..") &&
           strcmp(file + length - 4, ".png") == 0 &&
           strlen(path) == 6 + strlen(pet) + length;
}

static void request(int fd)
{
    char buffer[4096] = {0}, method[12], uri[120];
    if (read_message(fd, buffer, sizeof buffer, 1) <= 0 ||
        sscanf(buffer, "%11s %119s", method, uri) != 2 || uri[0] != '/') {
        text_response(fd, "400 Bad Request", "Invalid HTTP request.\n");
        return;
    }
    if (strcmp(method, "GET") != 0) {
        text_response(fd, "405 Method Not Allowed", "Only GET is supported.\n");
        return;
    }
    char *path = uri + 1;
    char *query = strchr(path, '?');
    int wants_english = query && strncmp(query + 1, "lang=en", 7) == 0 &&
                        (query[8] == '&' || query[8] == '\0');
    if (query)
        *query = '\0';
    if (strcmp(path, "healthz") == 0)
        text_response(fd, "200 OK", marker);
    else if (strcmp(path, "status.json") == 0)
        status_response(fd, wants_english);
    else if (strcmp(path, "language.json") == 0) {
        const char *body = choose_locale(0) ? "{\"language\":\"en\"}" : "{\"language\":\"zh-TW\"}";
        response_header(fd, "200 OK", "application/json; charset=utf-8", strlen(body));
        send_all(fd, body, strlen(body));
    }
    else if (!*path || strcmp(path, "index.html") == 0)
        serve_file(fd, "index.html", "text/html; charset=utf-8");
    else if (strcmp(path, "pet.css") == 0)
        serve_file(fd, path, "text/css; charset=utf-8");
    else if (strcmp(path, "pet.js") == 0 || strcmp(path, "strings.js") == 0)
        serve_file(fd, path, "text/javascript; charset=utf-8");
    else if (strcmp(path, "catalog.json") == 0)
        serve_file(fd, path, "application/json; charset=utf-8");
    else if (is_sprite(path))
        serve_file(fd, path, "image/png");
    else
        text_response(fd, "404 Not Found", "Not found.\n");
}

static int own_service(struct in_addr ip, unsigned port)
{
    int fd = connect_ipv4(ip, port);
    if (fd < 0)
        return 0;
    static const char probe[] = "GET /healthz HTTP/1.0\r\n\r\n";
    char reply[1024] = {0};
    int length = send_all(fd, probe, sizeof probe - 1) == 0
        ? read_message(fd, reply, sizeof reply, 0) : -1;
    close(fd);
    char *body = length > 0 ? strstr(reply, "\r\n\r\n") : NULL;
    return body && strcmp(body + 4, marker) == 0;
}

int main(int argc, char *argv[])
{
    const char *configured_dir = getenv("KOBO_DESK_PET_APP");
    if (configured_dir && *configured_dir)
        app_dir = configured_dir;
    signal(SIGPIPE, SIG_IGN);
    if (argc == 4 &&
        (!strcmp(argv[1], "--fullscreen") || !strcmp(argv[1], "--fullscreen-demo"))) {
        char *end;
        long nickel = strtol(argv[2], &end, 10);
        if (*end || nickel < 2 || nickel > INT_MAX)
            return 2;
        long watchdog = strtol(argv[3], &end, 10);
        if (*end || watchdog < 2 || watchdog > INT_MAX || watchdog == nickel)
            return 2;
        english = choose_locale(1);
        return fullscreen(app_dir, !strcmp(argv[1], "--fullscreen-demo"),
                          (pid_t)nickel, (pid_t)watchdog);
    }
    int detach = argc == 2 && strcmp(argv[1], "--start") == 0;
    if (argc > 2 || (argc == 2 && !detach))
        return 2;
    struct sockaddr_in local = {0};
    local.sin_family = AF_INET;
    local.sin_port = htons(APP_PORT);
    local.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    int server = socket(AF_INET, SOCK_STREAM, 0), enabled = 1;
    if (server < 0) {
        perror("Cannot create local socket");
        return 1;
    }
    setsockopt(server, SOL_SOCKET, SO_REUSEADDR, &enabled, sizeof enabled);
    if (bind(server, (void *)&local, sizeof local) < 0) {
        int error = errno;
        close(server);
        if (detach && error == EADDRINUSE && own_service(local.sin_addr, APP_PORT))
            return 0;
        errno = error;
        perror("Cannot open local port 17874");
        return error == EADDRNOTAVAIL ? LOOPBACK_UNAVAILABLE_EXIT : 1;
    }
    if (listen(server, 12) < 0) {
        perror("Cannot listen on local port 17874");
        close(server);
        return 1;
    }
    if (detach) {
        pid_t child = fork();
        if (child < 0) {
            perror("Cannot launch local service");
            return 1;
        }
        if (child > 0)
            return 0;
        setsid();
        int silent = open("/dev/null", O_RDWR);
        if (silent >= 0) {
            dup2(silent, 0);
            dup2(silent, 1);
            dup2(silent, 2);
            if (silent > 2)
                close(silent);
        }
    }
    for (;;) {
        int client = accept(server, NULL, NULL);
        if (client < 0) {
            if (errno == EINTR)
                continue;
            return 1;
        }
        limit_io(client);
        request(client);
        close(client);
    }
}
