import { NextResponse } from "next/server";
import { auth } from "@/auth";
import { prisma } from "@/lib/prisma";
import { writeAuditLog } from "@/lib/audit";
import { hasAnyRole } from "@/lib/rbac";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * Data Sanitization & Cleanup Endpoint:
 * Deletes corrupted Hospital and Branch records (names containing `%`,
 * `غير محدد`, or blank strings).
 *
 * This is a destructive maintenance action, so it is deliberately narrow:
 * POST only (a GET must never delete), an authenticated SUPER_ADMIN session
 * only (no internal sync token, no HR_MANAGER, no generic permission), not
 * on the middleware public allow-list, and every run is audit-logged.
 */
export async function POST() {
  try {
    const session = await auth();
    if (!session?.user) {
      return NextResponse.json({ success: false, message: "Unauthorized" }, { status: 401 });
    }
    if (!hasAnyRole(session, ["SUPER_ADMIN"])) {
      return NextResponse.json({ success: false, message: "Forbidden" }, { status: 403 });
    }

    const deletedHospitals = await prisma.hospital.deleteMany({
      where: { OR: [{ name: { contains: "%" } }, { name: "غير محدد" }, { name: "" }] }
    });
    const deletedBranches = await prisma.branch.deleteMany({
      where: { OR: [{ name: { contains: "%" } }, { name: "غير محدد" }, { name: "" }] }
    });

    await writeAuditLog({
      actorUserId: session.user.id,
      action: "hospitals:cleanup",
      entity: "hospital",
      metadata: {
        deletedHospitals: deletedHospitals.count,
        deletedBranches: deletedBranches.count
      }
    }).catch(() => undefined);

    return NextResponse.json({
      success: true,
      message: `تم تنظيف البيانات بنجاح: تم حذف (${deletedHospitals.count}) سجل مستشفى تالف و (${deletedBranches.count}) سجل فرع تالف.`,
      deletedHospitals: deletedHospitals.count,
      deletedBranches: deletedBranches.count
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return NextResponse.json({ success: false, message }, { status: 500 });
  }
}

export async function GET() {
  return NextResponse.json(
    { success: false, message: "Method not allowed: cleanup requires POST by a SUPER_ADMIN" },
    { status: 405 }
  );
}
