#ifndef BOBO_RECONNECT_H
#define BOBO_RECONNECT_H

#include <netinet/in.h>
#include <stddef.h>

#define KOBO_HTTP_REQUEST_BYTES 512

int kobo_reconnect_enabled(const char *directory);
int kobo_reconnect_active(void);
int kobo_reconnect_request(struct in_addr hint, const char *asset, const char *etag,
                           char *request, size_t capacity, struct sockaddr_in *target,
                           int wait_for_offer);
int kobo_reconnect_reply(const char *request, const char *reply, size_t size);
void kobo_reconnect_failed(const char *request);
void kobo_reconnect_retry(void);

#endif
