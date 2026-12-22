import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  AlertTriangle,
  CheckCircle2,
  QrCode,
  Trash2,
  HelpCircle,
  Compass,
  Info,
  FileText,
  ShieldAlert,
} from "lucide-react";
import { apiRequest } from "../api/client";
import StatusBadge from "../components/StatusBadge";
import { formatDateOnly } from "../utils/uploadValidation";

function CheckStatusBadge({ status }) {
  const s = (status || "").trim();
  if (
    s === "Matched" ||
    s === "No Mismatch Detected" ||
    s === "Photograph Placement Matched" ||
    s === "QR Code Matched" ||
    s === "Barcode Matched" ||
    s === "Barcode content matches printed student ID." ||
    s === "QR Code Verified" ||
    s === "Barcode Verified"
  ) {
    return (
      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-md text-xs font-semibold bg-[#ECFDF5] text-[#047857] border border-[#A7F3D0]">
        <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
        <span>{s}</span>
      </span>
    );
  }
  if (
    s === "Mismatch Found" ||
    s === "Photograph Placement Mismatch" ||
    s === "Barcode content does not match printed student ID." ||
    s.startsWith("QR Code Mismatch") ||
    s.startsWith("Barcode Mismatch")
  ) {
    return (
      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-md text-xs font-semibold bg-[#FEF2F2] text-[#B91C1C] border border-[#FECACA]">
        <AlertTriangle className="w-3.5 h-3.5" aria-hidden="true" />
        <span>{s}</span>
      </span>
    );
  }
  if (
    s === "Manual Review Required" ||
    s.includes("Manual Review Required") ||
    s === "Photograph Not Detected" ||
    s === "Barcode detected but could not be decoded." ||
    s === "Barcode Detected – QR Code Not Present"
  ) {
    return (
      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-md text-xs font-semibold bg-[#FFFBEB] text-[#B45309] border border-[#FDE68A]">
        <AlertTriangle className="w-3.5 h-3.5" aria-hidden="true" />
        <span>{s}</span>
      </span>
    );
  }
  if (
    s === "Could Not Verify" ||
    s === "Photograph Detected" ||
    s === "Barcode detected and decoded." ||
    s === "Barcode Not Present" ||
    s === "QR Code Not Detected" ||
    s === "Barcode Not Detected" ||
    s === "Barcode not detected."
  ) {
    return (
      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-md text-xs font-semibold bg-[#EFF6FF] text-[#1D4ED8] border border-[#BFDBFE]">
        <HelpCircle className="w-3.5 h-3.5" aria-hidden="true" />
        <span>{s}</span>
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-md text-xs font-semibold bg-[#F1F5F9] text-[#475569] border border-[#CBD5E1]">
      <Info className="w-3.5 h-3.5" aria-hidden="true" />
      <span>{s || "Could Not Verify"}</span>
    </span>
  );
}

export default function VerificationReportPage() {
  const { id } = useParams();
  const navigate = useNavigate();

  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    setLoading(true);
    setError("");
    apiRequest(`/api/verifications/${id}`)
      .then(setReport)
      .catch((err) => setError(err.message || "Unable to load verification report."))
      .finally(() => setLoading(false));
  }, [id]);

  const handleDelete = async () => {
    if (!window.confirm("Permanently delete this verification report and its uploaded document?")) {
      return;
    }
    setDeleting(true);
    try {
      await apiRequest(`/api/verifications/${id}`, { method: "DELETE" });
      navigate("/dashboard", { replace: true });
    } catch (err) {
      setError(err.message || "Failed to delete verification record.");
      setDeleting(false);
    }
  };

  if (loading) {
    return (
      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-12">
        <div className="card-surface p-6 text-sm text-[#475569]">Loading verification report...</div>
      </div>
    );
  }

  if (error || !report) {
    return (
      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-12 space-y-4">
        <div className="p-4 rounded-md bg-[#FEF2F2] border border-[#FECACA] text-sm text-[#B91C1C]">
          {error || "Verification report not found."}
        </div>
        <Link to="/dashboard" className="btn-secondary text-sm">
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Dashboard</span>
        </Link>
      </div>
    );
  }

  const refComp = report.reference_comparison || {};
  const userReport = refComp.user_report || null;
  const qrCodes = report.qr_results?.codes || [];

  const docInfo = userReport?.document_information || {
    document_type: report.document_type_label,
    board_or_institution: report.board_label || refComp.institution_name || "Not Specified",
    reference_used: refComp.reference_found
      ? "Category Reference Available"
      : "Reference Sample Not Available",
  };

  const aiAnalysis = userReport?.ai_content_analysis || {
    status: "Analysis Unavailable",
    headline: "Analysis Unavailable",
    summary: "Optional AI Content Analysis was not run for this verification report.",
  };

  const aiStatusLower = (aiAnalysis.status || "").toLowerCase();
  const isAiManipulated =
    aiStatusLower.includes("manipulated content detected") ||
    aiStatusLower === "ai manipulation detected";
  const isAiClean =
    aiStatusLower.includes("no ai manipulation") ||
    aiStatusLower === "no ai manipulation detected";
  const isAiRefConfirmed = aiStatusLower === "reference match confirmed";
  const isAiInconclusive = aiStatusLower === "analysis inconclusive";

  const aiBadgeClass = isAiManipulated
    ? "bg-[#FEF2F2] text-[#991B1B] border-[#FECACA]"
    : isAiClean
      ? "bg-[#ECFDF5] text-[#047857] border-[#A7F3D0]"
      : isAiRefConfirmed
        ? "bg-[#EFF6FF] text-[#1D4ED8] border-[#BFDBFE]"
        : isAiInconclusive
          ? "bg-[#FFFBEB] text-[#B45309] border-[#FDE68A]"
          : "bg-[#F1F5F9] text-[#475569] border-[#CBD5E1]";

  const isIdentityCard = report.document_type === "college_identity_card";
  const expectedCodeType = userReport?.qr_verification?.expected_code_type || (isIdentityCard ? "barcode" : "qr");

  const qrVerif = userReport?.qr_verification || {
    expected_code_type: expectedCodeType,
    show_qr_section: expectedCodeType !== "barcode",
    show_barcode_section: true,
    scan_outcome:
      expectedCodeType === "barcode"
        ? "Barcode Not Detected"
        : report.qr_results?.qr_scan_status || (qrCodes.length > 0 ? "QR Code Scanned Successfully" : "QR Code Not Detected"),
    match_outcome: qrCodes.length > 0 ? "Could Not Verify" : "QR Code Not Detected",
    auth_outcome: qrCodes.length > 0 ? "QR Code Could Not Be Authenticated" : null,
    qr_check_status: expectedCodeType === "barcode" ? null : qrCodes.length > 0 ? "Could Not Verify" : "QR Code Not Detected",
    barcode_check_status: "Barcode Not Detected",
    combined_code_status: expectedCodeType === "barcode" ? "Barcode Not Detected" : qrCodes.length > 0 ? "Could Not Verify" : "QR Code Not Detected",
    qr_formats: [],
    barcode_formats: [],
    barcode_summary:
      expectedCodeType === "barcode"
        ? "No barcode was detected on this College Identity Card."
        : "Barcodes are not expected for this academic document category.",
    summary:
      expectedCodeType === "barcode"
        ? "No barcode was detected on this College Identity Card."
        : qrCodes.length > 0
          ? "QR code scanned successfully, but its authenticity could not be confirmed without an official verification source."
          : "No QR code was detected on this document.",
  };

  const checks = userReport?.verification_checks || [
    {
      check: "Document Proportions & Structure",
      status: refComp.reference_found ? "Matched" : "Could Not Verify",
      note: refComp.reference_found
        ? "Fixed page structure and proportions align with the reference document."
        : "No genuine reference sample is available for full structural comparison.",
    },
    ...(qrVerif.show_qr_section !== false
      ? [
          {
            check: "QR Code",
            status: qrVerif.qr_check_status,
            note: qrVerif.summary,
          },
        ]
      : []),
    {
      check: "Barcode",
      status: qrVerif.barcode_check_status,
      note: qrVerif.barcode_summary,
    },
    {
      check: "Reference Document Comparison",
      status: refComp.reference_found ? "Matched" : "Manual Review Required",
      note: refComp.message || "Reference sample not available.",
    },
  ];

  const visibleChecks = checks.filter((item) => {
    if (qrVerif.show_qr_section === false && item.check === "QR Code") {
      return false;
    }
    return true;
  });

  const issuesFound =
    userReport?.issues_found ||
    (report.inconsistencies || []).map((item) => ({
      element: item.element || "Document Check",
      difference: item.difference || item.evidence,
      reason:
        item.reason ||
        "Please review this finding against an official original document.",
      severity: item.severity || "medium",
    }));

  const clarityMessage =
    userReport?.clarity_message ||
    "The uploaded document scan is clear enough for automated screening.";

  const explanationText =
    userReport?.explanation ||
    (report.explanation || "").split("\n\n")[0] ||
    "Automated screening checks were completed for this document.";

  const recommendationText =
    userReport?.recommendation ||
    "Please confirm the document directly with the issuing school, board, or university before making any official decision.";

  return (
    <div className="max-w-5xl mx-auto px-4 sm:px-6 py-8 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link to="/dashboard" className="btn-secondary text-sm">
          <ArrowLeft className="w-4 h-4" aria-hidden="true" />
          <span>Back to Dashboard</span>
        </Link>
        <button type="button" disabled={deleting} onClick={handleDelete} className="btn-danger">
          <Trash2 className="w-4 h-4" aria-hidden="true" />
          <span>{deleting ? "Deleting..." : "Delete Document & Report"}</span>
        </button>
      </div>

      {/* Overall Result Summary */}
      <section className="card-surface p-6 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4">
          <div className="space-y-2.5 flex-1">
            <span className="text-xs font-semibold uppercase tracking-wider text-[#64748B] block">
              Overall Verification Result
            </span>
            <div>
              <StatusBadge
                status={report.status}
                label={
                  report.status === "consistent"
                    ? "Correct – No Mismatches Detected"
                    : report.status_label
                }
                prominent
              />
            </div>
            {report.status === "consistent" && (
              <div className="rounded-md bg-[#ECFDF5] border border-[#A7F3D0] px-4 py-2.5 text-sm font-medium text-[#065F46]">
                The uploaded document has passed the verification checks. No suspicious differences were identified.
              </div>
            )}
            <h1 className="text-xl sm:text-2xl font-bold text-[#0F2744] break-all pt-1">
              {report.original_filename}
            </h1>
            <p className="text-sm text-[#475569]">
              Date of Analysis:{" "}
              <strong className="text-[#1E293B]">{formatDateOnly(report.created_at)}</strong>
            </p>
          </div>
          <div className="text-xs text-[#334155] bg-[#F8FAFC] border border-[#E2E8F0] rounded-md p-3.5 max-w-xs space-y-1">
            <p className="font-semibold text-[#0F2744]">Scan Clarity</p>
            <p>{clarityMessage}</p>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2">
          <div className="p-4 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] space-y-1.5">
            <h2 className="text-sm font-semibold text-[#0F2744]">Explanation</h2>
            <p className="text-sm text-[#334155] leading-relaxed">{explanationText}</p>
          </div>
          <div className="p-4 rounded-md bg-[#EFF6FF] border border-[#BFDBFE] space-y-1.5">
            <h2 className="text-sm font-semibold text-[#0F2744] flex items-center gap-1.5">
              <Compass className="w-4 h-4 text-[#1D4ED8]" aria-hidden="true" />
              <span>Recommendation</span>
            </h2>
            <p className="text-sm text-[#1E3A8A] leading-relaxed">{recommendationText}</p>
          </div>
        </div>
      </section>

      {/* Text-Only Document Summary & QR Verification */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        <section className="card-surface p-5 space-y-3">
          <h2 className="text-base font-semibold text-[#0F2744] flex items-center gap-2">
            <FileText className="w-4 h-4" aria-hidden="true" />
            <span>Document Category & Reference</span>
          </h2>
          <dl className="divide-y divide-[#E2E8F0] border border-[#E2E8F0] rounded-md text-sm">
            <div className="px-3.5 py-2.5 flex flex-col sm:flex-row sm:justify-between gap-1">
              <dt className="text-xs font-medium text-[#64748B]">Document Type</dt>
              <dd className="font-medium text-[#0F2744] sm:text-right">{docInfo.document_type}</dd>
            </div>
            <div className="px-3.5 py-2.5 flex flex-col sm:flex-row sm:justify-between gap-1">
              <dt className="text-xs font-medium text-[#64748B]">Board / Institution</dt>
              <dd className="font-medium text-[#0F2744] sm:text-right">
                {docInfo.board_or_institution}
              </dd>
            </div>
            <div className="px-3.5 py-2.5 flex flex-col sm:flex-row sm:justify-between gap-1">
              <dt className="text-xs font-medium text-[#64748B]">Reference Status</dt>
              <dd className="font-medium text-[#0F2744] sm:text-right">
                {refComp.reference_found ? "Reference Available" : "Reference Sample Not Available"}
              </dd>
            </div>
          </dl>
          <p className="text-xs text-[#64748B]">
            Student-specific information (such as name, register number, date of birth, and marks) is excluded from comparison and not used to flag mismatches.
          </p>
        </section>

        <section className="card-surface p-5 space-y-3">
          <h2 className="text-base font-semibold text-[#0F2744] flex items-center gap-2">
            <QrCode className="w-4 h-4" aria-hidden="true" />
            <span>
              {qrVerif.show_qr_section === false
                ? "Barcode Verification"
                : "QR Code & Barcode Verification"}
            </span>
          </h2>

          <div className="flex flex-wrap gap-2">
            {qrVerif.combined_code_status && (
              <CheckStatusBadge status={qrVerif.combined_code_status} />
            )}
            {qrVerif.auth_outcome && (
              <span className="inline-flex items-center px-2.5 py-0.5 rounded-md text-xs font-semibold bg-[#FFFBEB] border border-[#FDE68A] text-[#B45309]">
                {qrVerif.auth_outcome}
              </span>
            )}
          </div>

          <dl className="divide-y divide-[#E2E8F0] border border-[#E2E8F0] rounded-md text-xs">
            {qrVerif.show_qr_section !== false && (
              <>
                <div className="px-3.5 py-2 flex items-center justify-between gap-2">
                  <dt className="font-medium text-[#64748B]">
                    QR Code {qrVerif.qr_formats?.length ? `(${qrVerif.qr_formats.join(", ")})` : ""}
                  </dt>
                  <dd>
                    <CheckStatusBadge status={qrVerif.qr_check_status} />
                  </dd>
                </div>
                {qrVerif.qr_content_types?.length > 0 && (
                  <div className="px-3.5 py-2 flex items-center justify-between gap-2">
                    <dt className="font-medium text-[#64748B]">QR Content Format</dt>
                    <dd className="font-medium text-[#0F2744]">
                      {qrVerif.qr_content_types.join(", ")}
                    </dd>
                  </div>
                )}
              </>
            )}
            <div className="px-3.5 py-2 flex items-center justify-between gap-2">
              <dt className="font-medium text-[#64748B]">
                Barcode {qrVerif.barcode_formats?.length ? `(${qrVerif.barcode_formats.join(", ")})` : ""}
              </dt>
              <dd>
                <CheckStatusBadge status={qrVerif.barcode_check_status} />
              </dd>
            </div>
            {qrVerif.show_qr_section === false && qrVerif.barcode_format_status && (
              <div className="px-3.5 py-2 flex flex-col sm:flex-row sm:items-center justify-between gap-1">
                <dt className="font-medium text-[#64748B]">Barcode Format Rule</dt>
                <dd className="text-[#334155] sm:text-right">{qrVerif.barcode_format_status}</dd>
              </div>
            )}
          </dl>

          <p className="text-sm text-[#334155] leading-relaxed">{qrVerif.summary}</p>
          {qrVerif.show_qr_section !== false && qrVerif.barcode_summary && (
            <p className="text-xs text-[#475569] leading-relaxed">{qrVerif.barcode_summary}</p>
          )}

          <p className="text-xs text-[#64748B] pt-2 border-t border-[#E2E8F0]">
            {qrVerif.show_qr_section === false
              ? "Note: Decoding a barcode alone does not confirm identity card authenticity without a trusted reference or official institutional verification."
              : "Note: Decoding a QR code alone does not confirm document authenticity without a trusted reference or official issuing authority verification."}
          </p>
        </section>
      </div>

      {/* Verification Checks Table */}
      <section className="card-surface p-5 space-y-3">
        <h2 className="text-base font-semibold text-[#0F2744]">Verification Checks</h2>
        <div className="overflow-x-auto border border-[#E2E8F0] rounded-md">
          <table className="w-full text-left text-sm">
            <thead className="bg-[#F8FAFC] border-b border-[#E2E8F0] text-xs uppercase text-[#475569]">
              <tr>
                <th className="px-4 py-2.5 font-semibold">Element Checked</th>
                <th className="px-4 py-2.5 font-semibold">Result</th>
                <th className="px-4 py-2.5 font-semibold">Summary</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#E2E8F0]">
              {visibleChecks.map((row) => {
                const isPhotoPlacement = row.check === "Photograph Placement";
                const cleanedNote = isPhotoPlacement
                  ? (row.note || "")
                      .replace(
                        "Reference photograph placement coordinates are not available for automated placement comparison. Manual review is required.",
                        ""
                      )
                      .trim()
                  : row.note;
                return (
                  <tr key={row.check} className="align-top">
                    <td className="px-4 py-3 font-medium text-[#0F2744] whitespace-nowrap">
                      {row.check}
                    </td>
                    <td className="px-4 py-3 whitespace-nowrap">
                      <CheckStatusBadge status={row.status} />
                    </td>
                    <td className="px-4 py-3 text-xs text-[#475569] leading-relaxed">
                      {cleanedNote && <span>{cleanedNote}</span>}
                      {isPhotoPlacement && (
                        <span className={cleanedNote ? "block mt-1 text-[#64748B]" : "block"}>
                          Note: Only normalized photograph bounding-box position and dimensions are compared against the reference. Student faces, identities, and photo contents are never compared.
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* AI Content Analysis */}
      <section className="card-surface p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-[#0F2744]" aria-hidden="true" />
            <h2 className="text-base font-semibold text-[#0F2744]">AI Content Analysis</h2>
          </div>
          <span className={`inline-flex items-center px-3 py-1 rounded-md text-xs font-semibold border ${aiBadgeClass}`}>
            {aiAnalysis.status}
          </span>
        </div>
        <div
          className={`rounded-md border p-3.5 text-sm space-y-1.5 ${
            isAiManipulated
              ? "border-[#FECACA] bg-[#FEF2F2]"
              : isAiClean
                ? "border-[#A7F3D0] bg-[#ECFDF5]"
                : isAiRefConfirmed
                  ? "border-[#BFDBFE] bg-[#EFF6FF]"
                  : "border-[#E2E8F0] bg-[#F8FAFC]"
          }`}
        >
          <p className="text-[#1E293B] leading-relaxed">{aiAnalysis.summary}</p>
          <p className="text-xs text-[#64748B]">
            Note: Automated AI image indicators are advisory signals only and do not by themselves prove document authenticity or forgery.
          </p>
        </div>
      </section>

      {/* Specific Differences Found */}
      {issuesFound.length > 0 && (
        <section className="card-surface p-5 space-y-3">
          <h2 className="text-base font-semibold text-[#0F2744]">
            Specific Differences Found ({issuesFound.length})
          </h2>
          <div className="overflow-x-auto border border-[#E2E8F0] rounded-md">
            <table className="w-full text-left text-sm">
              <thead className="bg-[#F8FAFC] border-b border-[#E2E8F0] text-xs uppercase text-[#475569]">
                <tr>
                  <th className="px-4 py-2.5 font-semibold">Element Checked</th>
                  <th className="px-4 py-2.5 font-semibold">Difference Found</th>
                  <th className="px-4 py-2.5 font-semibold">Why It Requires Attention</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {issuesFound.map((item, idx) => (
                  <tr
                    key={idx}
                    className={`align-top ${
                      item.severity === "high" ? "bg-[#FEF2F2]/60" : "bg-[#FFFBEB]/60"
                    }`}
                  >
                    <td className="px-4 py-3 font-medium text-[#0F2744] whitespace-nowrap">
                      <span className="inline-flex items-center gap-1.5">
                        <AlertTriangle
                          className={`w-4 h-4 shrink-0 ${
                            item.severity === "high" ? "text-[#B91C1C]" : "text-[#B45309]"
                          }`}
                          aria-hidden="true"
                        />
                        <span>{item.element}</span>
                      </span>
                    </td>
                    <td className="px-4 py-3 text-sm text-[#1E293B]">{item.difference}</td>
                    <td className="px-4 py-3 text-xs text-[#475569] leading-relaxed">
                      {item.reason}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
