import {
  DEFAULT_PART_BYTES,
  originalStorageKey,
  parseSha256,
  planParts,
  S3_MAX_PARTS,
  titleFromFilename,
  validateUpload,
} from './upload-policy.js';

const GiB = 1024 ** 3;

describe('validateUpload', () => {
  const ok = { filename: 'Book.PDF', sizeBytes: 10_000_000, contentType: 'application/pdf' };

  it('accepts a PDF within the limit (extension check is case-insensitive)', () => {
    expect(validateUpload(ok, GiB)).toBeNull();
  });

  it('rejects other formats, mismatched types, empty and oversized files', () => {
    expect(validateUpload({ ...ok, filename: 'book.epub' }, GiB)?.code).toBe('UNSUPPORTED_FORMAT');
    expect(validateUpload({ ...ok, contentType: 'text/plain' }, GiB)?.code).toBe(
      'UNSUPPORTED_FORMAT',
    );
    expect(validateUpload({ ...ok, sizeBytes: 0 }, GiB)?.code).toBe('EMPTY_FILE');
    expect(validateUpload({ ...ok, sizeBytes: GiB + 1 }, GiB)?.code).toBe('FILE_TOO_LARGE');
  });
});

describe('planParts', () => {
  it('uses 16 MiB parts and at least one part', () => {
    expect(planParts(1)).toEqual({ partSizeBytes: DEFAULT_PART_BYTES, totalParts: 1 });
    expect(planParts(DEFAULT_PART_BYTES * 3 + 1).totalParts).toBe(4);
  });

  it('grows the part size to stay within the 10,000-part limit', () => {
    const { partSizeBytes, totalParts } = planParts(500 * GiB);
    expect(totalParts).toBeLessThanOrEqual(S3_MAX_PARTS);
    expect(partSizeBytes % (1024 * 1024)).toBe(0);
  });
});

describe('storage keys and titles', () => {
  it("keys live under the owner's prefix and ignore the filename's path", () => {
    expect(originalStorageKey('u1', 's1', '../../etc/passwd.pdf')).toBe(
      'users/u1/sources/s1/original.pdf',
    );
  });

  it('derives a readable title', () => {
    expect(titleFromFilename('/tmp/principles_of-marketing.pdf')).toBe('principles of marketing');
    expect(titleFromFilename('.pdf')).toBe('Untitled source');
  });

  it('parses only 64-character hex digests', () => {
    expect(parseSha256('a'.repeat(64))?.length).toBe(32);
    expect(parseSha256('xyz')).toBeNull();
  });
});
