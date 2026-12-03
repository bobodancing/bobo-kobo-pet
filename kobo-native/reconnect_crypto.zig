const std = @import("std");

export fn bobo_sha256(message: [*]const u8, length: usize, output: *[32]u8) void {
    std.crypto.hash.sha2.Sha256.hash(message[0..length], output, .{});
}

export fn bobo_hmac(message: [*]const u8, length: usize, key: *const [32]u8, output: *[32]u8) void {
    std.crypto.auth.hmac.sha2.HmacSha256.create(output, message[0..length], key);
}

export fn bobo_secure_equal(first: *const [32]u8, second: *const [32]u8) bool {
    return std.crypto.timing_safe.eql([32]u8, first.*, second.*);
}

test "RFC 4231 HMAC-SHA-256 and SHA-256 split request primitives" {
    const key = [_]u8{0x0b} ** 20 ++ [_]u8{0} ** 12;
    var digest: [32]u8 = undefined;
    bobo_hmac("Hi There", 8, &key, &digest);
    try std.testing.expectEqualStrings("b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7", &std.fmt.bytesToHex(digest, .lower));
    bobo_sha256("abc", 3, &digest);
    try std.testing.expectEqualStrings("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", &std.fmt.bytesToHex(digest, .lower));
    try std.testing.expect(bobo_secure_equal(&digest, &digest));
    var changed = digest;
    changed[31] ^= 1;
    try std.testing.expect(!bobo_secure_equal(&digest, &changed));
}
