import { randomUUID } from "crypto";
import { mkdir, writeFile } from "fs/promises";
import path from "path";
import { NextResponse, type NextRequest } from "next/server";
import { auth } from "@/auth";
import { hasAnyRole, hasPermission } from "@/lib/rbac";

// Hard cap for every upload through this route (images and documents).
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

// SVG is deliberately absent: it is scriptable XML and storing it as-is was a
// stored-XSS vector. Logos/photos must be raster images.
const imageTypes: Record<string, string> = {
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".png": "image/png",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".bmp": "image/bmp",
  ".tiff": "image/tiff",
  ".tif": "image/tiff",
  ".heic": "image/heic",
  ".heif": "image/heif",
  ".avif": "image/avif",
};

// Non-image document uploads (insurance policies, etc.) -- stored as-is (no
// image optimization), same extension allowlist as before minus nothing
// scriptable.
const documentTypes: Record<string, string> = {
  ".pdf": "application/pdf",
  ".doc": "application/msword",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".xls": "application/vnd.ms-excel",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".ppt": "application/vnd.ms-powerpoint",
  ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
};

function startsWithBytes(buffer: Buffer, bytes: number[], offset = 0) {
  if (buffer.length < offset + bytes.length) return false;
  return bytes.every((byte, index) => buffer[offset + index] === byte);
}

function asciiAt(buffer: Buffer, offset: number, text: string) {
  if (buffer.length < offset + text.length) return false;
  return buffer.toString("ascii", offset, offset + text.length) === text;
}

// Verify the file signature matches the claimed extension instead of
// trusting the client-supplied name/MIME type. Returns false for anything
// whose magic bytes do not match its extension (including renamed SVG/HTML).
function hasMatchingSignature(buffer: Buffer, extension: string) {
  switch (extension) {
    case ".jpg":
    case ".jpeg":
      return startsWithBytes(buffer, [0xff, 0xd8, 0xff]);
    case ".png":
      return startsWithBytes(buffer, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
    case ".gif":
      return asciiAt(buffer, 0, "GIF87a") || asciiAt(buffer, 0, "GIF89a");
    case ".webp":
      return asciiAt(buffer, 0, "RIFF") && asciiAt(buffer, 8, "WEBP");
    case ".bmp":
      return asciiAt(buffer, 0, "BM");
    case ".tiff":
    case ".tif":
      return startsWithBytes(buffer, [0x49, 0x49, 0x2a, 0x00]) || startsWithBytes(buffer, [0x4d, 0x4d, 0x00, 0x2a]);
    case ".heic":
    case ".heif":
    case ".avif": {
      if (!asciiAt(buffer, 4, "ftyp")) return false;
      const brand = buffer.toString("ascii", 8, 12);
      const brands: Record<string, string[]> = {
        ".heic": ["heic", "heix", "hevc", "heim", "heis", "hevm", "hevs"],
        ".heif": ["mif1", "mif2", "msf1", "heic", "heix"],
        ".avif": ["avif", "avis"],
      };
      return brands[extension].includes(brand);
    }
    case ".pdf":
      return asciiAt(buffer, 0, "%PDF-");
    case ".doc":
    case ".xls":
    case ".ppt":
      // Legacy OLE2 compound file.
      return startsWithBytes(buffer, [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]);
    case ".docx":
    case ".xlsx":
    case ".pptx":
      // OOXML is a ZIP container.
      return startsWithBytes(buffer, [0x50, 0x4b, 0x03, 0x04]);
    default:
      return false;
  }
}

// Folder comes from the client; keep it to a single safe path segment so it
// can never traverse out of the documents prefix (../, absolute paths, etc.).
function sanitizeFolder(value: unknown) {
  const cleaned = String(value || "insurance")
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);
  return cleaned || "insurance";
}

type OptimizedImage = {
  buffer: Buffer;
  extension: string;
  type: string;
};

async function optimizeImage(bytes: Buffer, extension: string, fallbackType: string): Promise<OptimizedImage> {
  try {
    const sharp = (await import("sharp")).default;
    const buffer = await sharp(bytes, { failOn: "none" })
      .rotate()
      .resize({ width: 1600, height: 1600, fit: "inside", withoutEnlargement: true })
      .webp({ quality: 84, effort: 4 })
      .toBuffer();
    return { buffer, extension: ".webp", type: "image/webp" };
  } catch {
    // Signature was already verified against the extension, so storing the
    // original bytes under that validated extension/type is safe. The type
    // comes from our allowlist, never from the client.
    return { buffer: bytes, extension, type: fallbackType };
  }
}

async function uploadToSupabaseStorage(buffer: Buffer, fileName: string, contentType: string, folder = "profile-photos") {
  const supabaseUrl = process.env.SUPABASE_URL || process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key = process.env.SUPABASE_SERVICE_ROLE_KEY || process.env.SUPABASE_SERVICE_ROLE || process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
  const bucket = process.env.SUPABASE_EMPLOYEE_BUCKET || 'employee-files';
  if (!supabaseUrl || !key) return null;
  const objectPath = `${folder}/${new Date().toISOString().slice(0, 10)}/${fileName}`;
  const endpoint = `${supabaseUrl.replace(/\/$/, '')}/storage/v1/object/${bucket}/${objectPath}`;
  const response = await fetch(endpoint, {
    method: 'POST',
    headers: { apikey: key, Authorization: `Bearer ${key}`, 'Content-Type': contentType, 'x-upsert': 'true' },
    body: new Uint8Array(buffer),
  }).catch(() => null);
  if (!response?.ok) return null;
  // NOTE: callers persist this URL (profile photos, document records), so a
  // short-lived signed URL would break stored links when it expires. Moving
  // to a private bucket needs a download-proxy/signed-on-read change across
  // the UI; until then the bucket must be treated as public-by-link and
  // sensitive documents should not rely on URL secrecy. Random UUID names,
  // the size cap, signature checks and permission checks above limit abuse.
  return `${supabaseUrl.replace(/\/$/, '')}/storage/v1/object/public/${bucket}/${objectPath}`;
}

function dataUrlFromImage(image: OptimizedImage) {
  return `data:${image.type};base64,${image.buffer.toString("base64")}`;
}

export async function POST(request: NextRequest) {
  try {
    const session = await auth();
    if (!session?.user) {
      return NextResponse.json({ success: false, message: "Unauthorized" }, { status: 401 });
    }
    const roles = session.user.roles as string[] | undefined;
    const permissions = session.user.permissions as string[] | undefined;

    const formData = await request.formData();
    const file = formData.get("file");
    if (!(file instanceof File)) {
      return NextResponse.json({ success: false, message: "File is required" }, { status: 400 });
    }
    if (file.size === 0 || file.size > MAX_UPLOAD_BYTES) {
      return NextResponse.json({ success: false, message: "File must be between 1 byte and 10MB" }, { status: 413 });
    }

    const extension = path.extname(file.name).toLowerCase();
    const kind = String(formData.get("kind") || "image");

    if (kind === "document") {
      // Documents are HR records (insurance etc.): require a document or
      // employee management permission, not merely a signed-in session.
      const canUploadDocument =
        hasAnyRole(session, ["SUPER_ADMIN", "HR_MANAGER"]) ||
        hasPermission(permissions, { action: "manage", resource: "documents" }, roles) ||
        hasPermission(permissions, { action: "manage", resource: "employees" }, roles);
      if (!canUploadDocument) {
        return NextResponse.json({ success: false, message: "Forbidden" }, { status: 403 });
      }
      const contentType = documentTypes[extension];
      if (!contentType) {
        return NextResponse.json({ success: false, message: "Unsupported document file" }, { status: 400 });
      }
      const rawBytes = Buffer.from(await file.arrayBuffer());
      if (!hasMatchingSignature(rawBytes, extension)) {
        return NextResponse.json({ success: false, message: "File content does not match its type" }, { status: 400 });
      }
      const fileName = randomUUID() + extension;

      const documentFolder = sanitizeFolder(formData.get("folder"));
      const supabaseUrl = await uploadToSupabaseStorage(rawBytes, fileName, contentType, `documents/${documentFolder}`);
      if (supabaseUrl) {
        return NextResponse.json({ success: true, url: supabaseUrl, fileName: file.name, size: rawBytes.length, type: contentType, storage: "supabase-storage" });
      }
      try {
        const uploadDir = path.join(process.cwd(), "public", "uploads");
        await mkdir(uploadDir, { recursive: true });
        await writeFile(path.join(uploadDir, fileName), rawBytes);
        return NextResponse.json({ success: true, url: "/uploads/" + fileName, fileName: file.name, size: rawBytes.length, type: contentType, storage: "public-uploads" });
      } catch {
        return NextResponse.json({ success: true, url: `data:${contentType};base64,${rawBytes.toString("base64")}`, fileName: file.name, size: rawBytes.length, type: contentType, storage: "inline-data-url" });
      }
    }

    // Images: profile photos (employee self-service), employee photos and
    // logos (HR/admin). Require a known role or a relevant permission --
    // a bare authenticated session with no role/permission is not enough.
    const canUploadImage =
      hasAnyRole(session, ["SUPER_ADMIN", "HR_MANAGER", "PAYROLL_MANAGER", "PAYROLL_OFFICER", "RECRUITER", "SUPERVISOR", "MANAGER", "EMPLOYEE"]) ||
      hasPermission(permissions, { action: "read", resource: "dashboard" }, roles) ||
      hasPermission(permissions, { action: "manage", resource: "employees" }, roles) ||
      hasPermission(permissions, { action: "manage", resource: "documents" }, roles) ||
      hasPermission(permissions, { action: "manage", resource: "settings" }, roles);
    if (!canUploadImage) {
      return NextResponse.json({ success: false, message: "Forbidden" }, { status: 403 });
    }

    const imageType = imageTypes[extension];
    if (!imageType) {
      return NextResponse.json({ success: false, message: "Unsupported image file" }, { status: 400 });
    }

    const rawBytes = Buffer.from(await file.arrayBuffer());
    if (!hasMatchingSignature(rawBytes, extension)) {
      return NextResponse.json({ success: false, message: "File content does not match its type" }, { status: 400 });
    }
    const optimized = await optimizeImage(rawBytes, extension, imageType);
    const fileName = randomUUID() + optimized.extension;
    const uploadDir = path.join(process.cwd(), "public", "uploads");

    const supabaseUrl = await uploadToSupabaseStorage(optimized.buffer, fileName, optimized.type);
    if (supabaseUrl) {
      return NextResponse.json({
        success: true,
        url: supabaseUrl,
        fileName: file.name,
        size: optimized.buffer.length,
        originalSize: file.size,
        type: optimized.type,
        storage: "supabase-storage"
      });
    }

    try {
      await mkdir(uploadDir, { recursive: true });
      await writeFile(path.join(uploadDir, fileName), optimized.buffer);
      return NextResponse.json({
        success: true,
        url: "/uploads/" + fileName,
        fileName: file.name,
        size: optimized.buffer.length,
        originalSize: file.size,
        type: optimized.type,
        storage: "public-uploads"
      });
    } catch (fileSystemError) {
      const url = dataUrlFromImage(optimized);
      return NextResponse.json({
        success: true,
        url,
        fileName: file.name,
        size: optimized.buffer.length,
        originalSize: file.size,
        type: optimized.type,
        storage: "inline-data-url"
      });
    }
  } catch (error) {
    const message = error instanceof Error ? error.message : "Upload failed";
    return NextResponse.json(
      {
        success: false,
        message
      },
      {
        status: 500
      }
    );
  }
}
