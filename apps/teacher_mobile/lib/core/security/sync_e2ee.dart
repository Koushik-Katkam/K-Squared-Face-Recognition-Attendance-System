import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';
import 'package:pointycastle/export.dart';

/// End-to-End Authenticated Envelope Encryption compatible 1:1 with Python SyncCryptoAuthority.
/// Protocol: ECDH (P-256 / secp256r1) + HKDF-SHA256 + AES-256-GCM (128-bit tag + AAD binding).
class SyncE2ee {
  static final ECDomainParameters _domainParams = ECCurve_secp256r1();

  static SecureRandom _secureRandom() {
    final fortuna = FortunaRandom();
    final rng = Random.secure();
    final seed = Uint8List.fromList(List<int>.generate(32, (_) => rng.nextInt(256)));
    fortuna.seed(KeyParameter(seed));
    return fortuna;
  }

  static Uint8List _randomBytes(int length) {
    final rng = Random.secure();
    return Uint8List.fromList(List<int>.generate(length, (_) => rng.nextInt(256)));
  }

  /// Generates an ephemeral EC P-256 keypair in RAM.
  static AsymmetricKeyPair<ECPublicKey, ECPrivateKey> generateEphemeralKeyPair() {
    final gen = ECKeyGenerator()
      ..init(ParametersWithRandom(ECKeyGeneratorParameters(_domainParams), _secureRandom()));
    final pair = gen.generateKeyPair();
    return AsymmetricKeyPair<ECPublicKey, ECPrivateKey>(
      pair.publicKey,
      pair.privateKey,
    );
  }

  /// Encodes EC P-256 public key as 65-byte uncompressed X9.62 point base64.
  static String encodePublicPointB64(ECPublicKey pub) {
    final encoded = pub.Q!.getEncoded(false);
    return base64Encode(encoded);
  }

  /// Decodes 65-byte uncompressed X9.62 point base64 into EC P-256 public key.
  static ECPublicKey decodePublicPointB64(String b64) {
    final bytes = base64Decode(b64.trim());
    final point = _domainParams.curve.decodePoint(bytes);
    if (point == null || point.isInfinity) {
      throw const FormatException('Invalid EC P-256 public key point.');
    }
    return ECPublicKey(point, _domainParams);
  }

  static Uint8List _bigIntToFixedBytes(BigInt number, int length) {
    final out = Uint8List(length);
    var n = number;
    for (int i = length - 1; i >= 0; i--) {
      out[i] = (n & BigInt.from(0xff)).toInt();
      n = n >> 8;
    }
    return out;
  }

  static Uint8List _deriveAes256Key({
    required ECPrivateKey privateKey,
    required ECPublicKey peerPublicKey,
    required Uint8List salt,
    required String aad,
  }) {
    final agreement = ECDHBasicAgreement()..init(privateKey);
    final sharedBigInt = agreement.calculateAgreement(peerPublicKey);
    final sharedSecret = _bigIntToFixedBytes(sharedBigInt, 32);

    final info = utf8.encode('k2-e2ee-sync-v1|$aad');
    final hkdf = HKDFKeyDerivator(SHA256Digest())
      ..init(HkdfParameters(sharedSecret, 32, salt, Uint8List.fromList(info)));

    final aesKey = Uint8List(32);
    hkdf.deriveKey(null, 0, aesKey, 0);
    return aesKey;
  }

  /// Encrypts JSON-serializable map into an authenticated E2EE envelope targeting [serverPointB64].
  static Map<String, String> encryptEnvelope({
    required String keyId,
    required String serverPointB64,
    required Map<String, dynamic> payload,
    required String aad,
  }) {
    final eph = generateEphemeralKeyPair();
    final serverPub = decodePublicPointB64(serverPointB64);
    final salt = _randomBytes(16);
    final nonce = _randomBytes(12);
    final aesKey = _deriveAes256Key(
      privateKey: eph.privateKey,
      peerPublicKey: serverPub,
      salt: salt,
      aad: aad,
    );

    final plaintext = Uint8List.fromList(utf8.encode(jsonEncode(payload)));
    final aadBytes = Uint8List.fromList(utf8.encode(aad));
    final gcm = GCMBlockCipher(AESEngine())
      ..init(true, AEADParameters(KeyParameter(aesKey), 128, nonce, aadBytes));
    final ciphertext = gcm.process(plaintext);

    return {
      'key_id': keyId,
      'sender_point_b64': encodePublicPointB64(eph.publicKey),
      'salt_b64': base64Encode(salt),
      'nonce_b64': base64Encode(nonce),
      'ciphertext_b64': base64Encode(ciphertext),
      'aad': aad,
    };
  }

  /// Decrypts an E2EE envelope addressed to [clientPrivateKey], verifying AES-GCM auth tag & AAD.
  static Map<String, dynamic> decryptEnvelope({
    required ECPrivateKey clientPrivateKey,
    required Map<String, dynamic> envelope,
    required String expectedAad,
  }) {
    final aad = envelope['aad']?.toString() ?? '';
    if (aad != expectedAad) {
      throw const FormatException('Sync envelope AAD verification failed.');
    }

    final senderPub = decodePublicPointB64(envelope['sender_point_b64'] as String);
    final salt = Uint8List.fromList(base64Decode(envelope['salt_b64'] as String));
    final nonce = Uint8List.fromList(base64Decode(envelope['nonce_b64'] as String));
    final ciphertext = Uint8List.fromList(base64Decode(envelope['ciphertext_b64'] as String));
    if (salt.length != 16 || nonce.length != 12) {
      throw const FormatException('Invalid encrypted envelope header parameters.');
    }

    final aesKey = _deriveAes256Key(
      privateKey: clientPrivateKey,
      peerPublicKey: senderPub,
      salt: salt,
      aad: expectedAad,
    );

    final aadBytes = Uint8List.fromList(utf8.encode(expectedAad));
    final gcm = GCMBlockCipher(AESEngine())
      ..init(false, AEADParameters(KeyParameter(aesKey), 128, nonce, aadBytes));
    final plaintext = gcm.process(ciphertext);
    return jsonDecode(utf8.decode(plaintext)) as Map<String, dynamic>;
  }
}
