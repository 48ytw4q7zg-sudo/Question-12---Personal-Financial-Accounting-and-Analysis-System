package com.example.finance.util;

import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.UnsupportedJwtException;
import javax.crypto.spec.SecretKeySpec;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import javax.crypto.SecretKey;

import static org.junit.jupiter.api.Assertions.*;

class JwtUtilsSecurityTest {

  private static final String JWT_SECRET = "test-only-jwt-secret-with-at-least-32-bytes";
  private SecretKey encryptionKey;

  @BeforeEach
  void setUp() {
    JwtUtils.init(JWT_SECRET, 60_000L);
    encryptionKey = new SecretKeySpec(new byte[32], "AES");
  }

  @Test
  void acceptsOnlyTheSignedJwsShapeGeneratedByThisApplication() {
    String token = JwtUtils.generateToken(42L, "test-user", 2);
    JwtUtils.JwtPayload payload = JwtUtils.parseTokenPayload(token);

    assertNotNull(payload);
    assertEquals(42L, payload.getUserId());
    assertEquals("test-user", payload.getUsername());
    assertEquals(2, payload.getRole());
  }

  @Test
  void rejectsCompressedJweBeforeDecompression() {
    String compressedJwe = Jwts.builder()
        .subject("attacker-controlled-payload")
        .compressWith(Jwts.ZIP.DEF)
        .encryptWith(encryptionKey, Jwts.ENC.A256GCM)
        .compact();

    assertThrows(UnsupportedJwtException.class,
        () -> JwtUtils.parserBuilder()
            .decryptWith(encryptionKey)
            .build()
            .parseEncryptedClaims(compressedJwe));
  }

  @Test
  void rejectsCompressedJweFromTheApplicationTokenEntryPoint() {
    String compressedJwe = Jwts.builder()
        .subject("attacker-controlled-payload")
        .compressWith(Jwts.ZIP.DEF)
        .encryptWith(encryptionKey, Jwts.ENC.A256GCM)
        .compact();

    assertNull(JwtUtils.parseTokenPayload(compressedJwe));
  }
}
