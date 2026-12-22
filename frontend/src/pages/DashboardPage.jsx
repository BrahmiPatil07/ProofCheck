import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Upload,
  FileText,
  AlertCircle,
  Trash2,
  Eye,
  Info,
  FolderOpen,
  CheckCircle2,
  X,
} from "lucide-react";
import { apiRequest, uploadWithProgress } from "../api/client";
import StatusBadge from "../components/StatusBadge";
import {
  DOCUMENT_TYPES,
  TENTH_BOARDS,
  formatFileSize,
  formatTimestamp,
  validateSelectedFile,
} from "../utils/uploadValidation";

export default function DashboardPage() {
  const navigate = useNavigate();

  const [documentType, setDocumentType] = useState("10th_marks_card");
  const [board, setBoard] = useState("");
  const [selectedRefId, setSelectedRefId] = useState("");
  const [references, setReferences] = useState([]);
  const [librarySlots, setLibrarySlots] = useState([]);
  const [history, setHistory] = useState([]);
  const [loadingData, setLoadingData] = useState(true);

  const [file, setFile] = useState(null);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [fileError, setFileError] = useState("");
  const [submitError, setSubmitError] = useState("");
  const [uploadProgress, setUploadProgress] = useState(0);
  const [submitting, setSubmitting] = useState(false);
  const [aiConsent, setAiConsent] = useState(false);
  const [aiQuota, setAiQuota] = useState(null);

  const [filterType, setFilterType] = useState("all");
  const [filterStatus, setFilterStatus] = useState("all");
  const [deletingId, setDeletingId] = useState(null);

  const requiresBoard = documentType === "10th_marks_card";
  const boardReady = !requiresBoard || Boolean(board);

  const loadWorkspaceData = useCallback(async () => {
    setLoadingData(true);
    try {
      const [histRes, refsRes, libRes, capRes] = await Promise.all([
        apiRequest("/api/verifications"),
        apiRequest("/api/references"),
        apiRequest("/api/references/library-status"),
        apiRequest("/api/system/capabilities").catch(() => null),
      ]);
      setHistory(histRes);
      setReferences(refsRes);
      setLibrarySlots(libRes);
      if (capRes) {
        setAiQuota({
          configured: Boolean(capRes.ai_detector_configured),
          monthlyLimit: capRes.ai_monthly_limit ?? 50,
          scansUsed: capRes.ai_scans_used ?? 0,
          scansRemaining: capRes.ai_scans_remaining ?? 0,
        });
      }
    } catch (err) {
      setSubmitError(err.message || "Failed to load verification workspace.");
    } finally {
      setLoadingData(false);
    }
  }, []);

  useEffect(() => {
    loadWorkspaceData();
  }, [loadWorkspaceData]);

  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  useEffect(() => {
    if (documentType !== "10th_marks_card") {
      setBoard("");
    }
    setSelectedRefId("");
  }, [documentType]);

  useEffect(() => {
    setSelectedRefId("");
  }, [board]);

  const matchingReferences = useMemo(() => {
    if (!boardReady) return [];
    return references.filter((r) => {
      if (r.document_type !== documentType) return false;
      if (requiresBoard) return r.board === board;
      return !r.board;
    });
  }, [references, documentType, board, requiresBoard, boardReady]);

  const currentLibrarySlot = useMemo(() => {
    if (!boardReady) return null;
    return librarySlots.find(
      (s) => s.document_type === documentType && (requiresBoard ? s.board === board : !s.board)
    );
  }, [librarySlots, documentType, board, requiresBoard, boardReady]);

  const handleFileChange = (chosenFile) => {
    setFileError("");
    setSubmitError("");
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      setPreviewUrl(null);
    }
    if (!chosenFile) {
      setFile(null);
      return;
    }

    const validationError = validateSelectedFile(chosenFile);
    if (validationError) {
      setFile(null);
      setFileError(validationError);
      return;
    }

    setFile(chosenFile);
    if (chosenFile.type.startsWith("image/")) {
      setPreviewUrl(URL.createObjectURL(chosenFile));
    }
  };

  const clearSelectedFile = () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    setPreviewUrl(null);
    setFile(null);
    setFileError("");
  };

  const handleVerifySubmit = async (e) => {
    e.preventDefault();
    setSubmitError("");

    if (requiresBoard && !board) {
      setSubmitError("Please select a board (Karnataka State Board or CBSE) before uploading.");
      return;
    }

    const validationError = validateSelectedFile(file);
    if (validationError) {
      setFileError(validationError);
      return;
    }

    const formData = new FormData();
    formData.append("document_type", documentType);
    if (requiresBoard && board) {
      formData.append("board", board);
    }
    if (selectedRefId) {
      formData.append("reference_id", selectedRefId);
    }
    formData.append("ai_consent", aiConsent ? "true" : "false");
    formData.append("file", file);

    setSubmitting(true);
    setUploadProgress(0);
    try {
      const result = await uploadWithProgress("/api/verifications", formData, (pct) =>
        setUploadProgress(pct)
      );
      navigate(`/verifications/${result.id}`);
    } catch (err) {
      setSubmitError(err.message || "Document verification failed.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteRecord = async (id) => {
    if (!window.confirm("Delete this verification record and its stored files permanently?")) {
      return;
    }
    setDeletingId(id);
    try {
      await apiRequest(`/api/verifications/${id}`, { method: "DELETE" });
      setHistory((prev) => prev.filter((item) => item.id !== id));
    } catch (err) {
      setSubmitError(err.message || "Could not delete verification record.");
    } finally {
      setDeletingId(null);
    }
  };

  const filteredHistory = useMemo(() => {
    return history.filter((item) => {
      if (filterType !== "all" && item.document_type !== filterType) return false;
      if (filterStatus !== "all" && item.status !== filterStatus) return false;
      return true;
    });
  }, [history, filterType, filterStatus]);

  const recentResults = history.slice(0, 3);

  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-6 py-8 space-y-8">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#0F2744]">Document Verification Dashboard</h1>
          <p className="text-sm text-[#475569] mt-1">
            Select document category and board, upload your file, and compare against the Reference Library.
          </p>
        </div>
        <Link to="/references" className="btn-secondary text-sm self-start">
          <FolderOpen className="w-4 h-4" aria-hidden="true" />
          <span>Reference Library ({references.length})</span>
        </Link>
      </div>

      {/* Upload & Screening Form */}
      <section className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <form onSubmit={handleVerifySubmit} className="lg:col-span-7 card-surface p-6 space-y-5">
          <h2 className="text-lg font-semibold text-[#0F2744]">Verify Academic Document</h2>

          {/* Step 1: Document Type */}
          <div>
            <label htmlFor="doc-type" className="block text-sm font-medium text-[#1E293B] mb-1">
              Step 1: Select Document Type
            </label>
            <select
              id="doc-type"
              value={documentType}
              onChange={(e) => setDocumentType(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-md border border-[#CBD5E1] bg-white focus:outline-none focus:ring-2 focus:ring-[#1D4ED8]"
            >
              {DOCUMENT_TYPES.map((dt) => (
                <option key={dt.key} value={dt.key}>
                  {dt.label}
                </option>
              ))}
            </select>
          </div>

          {/* Step 2: Board Selection (Required for 10th Marks Card) */}
          {requiresBoard && (
            <div className="p-4 rounded-md bg-[#F8FAFC] border border-[#CBD5E1] space-y-2.5">
              <label className="block text-sm font-semibold text-[#0F2744]">
                Step 2: Select Examination Board (Required before uploading)
              </label>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {TENTH_BOARDS.map((b) => {
                  const active = board === b.key;
                  return (
                    <button
                      key={b.key}
                      type="button"
                      onClick={() => setBoard(b.key)}
                      className={`text-left px-3.5 py-2.5 rounded-md border text-sm font-medium transition-colors ${
                        active
                          ? "bg-[#0F2744] text-white border-[#0F2744]"
                          : "bg-white text-[#1E293B] border-[#CBD5E1] hover:border-[#0F2744]"
                      }`}
                    >
                      {b.label}
                    </button>
                  );
                })}
              </div>
              <p className="text-xs text-[#475569]">
                CBSE 10th Marks Cards and Karnataka State Board SSLC Marks Cards are strictly
                isolated and never cross-compared.
              </p>
            </div>
          )}

          {/* Reference Sample Status / Auto-Selection */}
          <div>
            <label htmlFor="ref-select" className="block text-sm font-medium text-[#1E293B] mb-1">
              Reference Document Selection
            </label>
            {!boardReady ? (
              <div className="p-3 rounded-md bg-[#EFF6FF] border border-[#BFDBFE] text-xs text-[#1E3A8A] flex items-start gap-2">
                <Info className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
                <span>Select the examination board above to load the matching reference category.</span>
              </div>
            ) : matchingReferences.length > 0 ? (
              <div className="space-y-2">
                <div className="p-2.5 rounded-md bg-[#ECFDF5] border border-[#A7F3D0] text-xs text-[#047857] flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
                  <span>
                    {`${matchingReferences.length} matching reference sample(s) available for ${currentLibrarySlot?.title || "this category"}. Automatic comparison enabled.`}
                  </span>
                </div>
                <select
                  id="ref-select"
                  value={selectedRefId}
                  onChange={(e) => setSelectedRefId(e.target.value)}
                  className="w-full px-3 py-2 text-sm rounded-md border border-[#CBD5E1] bg-white focus:outline-none focus:ring-2 focus:ring-[#1D4ED8]"
                >
                  <option value="">
                    Auto-select best matching reference ({matchingReferences.length} available)
                  </option>
                  {matchingReferences.map((ref) => (
                    <option key={ref.id} value={ref.id}>
                      {ref.is_system_reference ? "[Preloaded Library] " : "[Personal] "}
                      {ref.institution_name} — Version {ref.document_version}
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <div className="p-3 rounded-md bg-[#FFFBEB] border border-[#FDE68A] text-xs text-[#78350F] flex items-start gap-2">
                <Info className="w-4 h-4 shrink-0 mt-0.5 text-[#B45309]" aria-hidden="true" />
                <div>
                  <strong>Reference Sample Not Available</strong> for this category
                  {requiresBoard && board
                    ? ` (${TENTH_BOARDS.find((b) => b.key === board)?.shortLabel})`
                    : ""}
                  . You can still run OCR and visual checks; the report will return{" "}
                  <strong>Inconclusive</strong> until a genuine reference is added in{" "}
                  <Link to="/references" className="underline font-medium">
                    Reference Library
                  </Link>
                  .
                </div>
              </div>
            )}
          </div>

          {/* Step 3: File Upload */}
          <div>
            <label htmlFor="doc-file" className="block text-sm font-medium text-[#1E293B] mb-1">
              {requiresBoard ? "Step 3: Upload Document File" : "Step 2: Upload Document File"} (PDF,
              JPG, JPEG, PNG — Max 10 MB)
            </label>
            <div
              className={`border-2 border-dashed rounded-md p-5 text-center ${
                boardReady
                  ? "border-[#CBD5E1] bg-[#F8FAFC]"
                  : "border-[#E2E8F0] bg-[#F1F5F9] opacity-60"
              }`}
            >
              <input
                id="doc-file"
                type="file"
                disabled={!boardReady}
                accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
                onChange={(e) => handleFileChange(e.target.files?.[0] || null)}
                className="hidden"
              />
              <label
                htmlFor="doc-file"
                className={`${
                  boardReady ? "cursor-pointer" : "cursor-not-allowed"
                } inline-flex flex-col items-center gap-2 text-sm text-[#334155]`}
              >
                <Upload className="w-6 h-6 text-[#0F2744]" aria-hidden="true" />
                <span className="font-medium text-[#0F2744]">
                  {!boardReady
                    ? "Select a 10th board first to enable upload"
                    : file
                    ? "Choose a different file"
                    : "Select a PDF or image file"}
                </span>
                <span className="text-xs text-[#64748B]">
                  Accepted: .pdf, .jpg, .jpeg, .png up to 10 MB
                </span>
              </label>
            </div>
          </div>

          {fileError && (
            <div className="p-3 rounded-md bg-[#FEF2F2] border border-[#FECACA] text-sm text-[#B91C1C] flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{fileError}</span>
            </div>
          )}

          {submitError && (
            <div className="p-3 rounded-md bg-[#FEF2F2] border border-[#FECACA] text-sm text-[#B91C1C] flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{submitError}</span>
            </div>
          )}

          {submitting && (
            <div className="space-y-1.5">
              <div className="flex justify-between text-xs font-medium text-[#334155]">
                <span>
                  {uploadProgress < 100
                    ? "Uploading document..."
                    : "Running OCR, visual checks, QR decoding, and reference comparison..."}
                </span>
                <span>{uploadProgress}%</span>
              </div>
              <div className="w-full h-2 bg-[#E2E8F0] rounded-sm overflow-hidden">
                <div
                  className="h-full bg-[#0F2744] transition-all duration-150"
                  style={{ width: `${uploadProgress}%` }}
                />
              </div>
            </div>
          )}

          <div className="rounded border border-[#E2E8F0] bg-[#F8FAFC] p-3">
            <label className="flex items-start gap-2.5 text-xs text-[#334155] cursor-pointer">
              <input
                type="checkbox"
                checked={aiConsent}
                onChange={(e) => setAiConsent(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-[#CBD5E1] text-[#0F2744]"
              />
              <span>
                <span className="font-medium text-[#0F2744]">
                  Include optional AI Content Analysis (Reality Defender)
                </span>
                <span className="block mt-0.5 text-[#64748B]">
                  When selected, your uploaded document image (or rendered PDF pages) is sent to Reality Defender to check for indicators of AI-generated or manipulated content.
                  {aiQuota && !aiQuota.configured
                    ? " AI detector key is not currently configured on the server."
                    : aiQuota
                      ? ` Monthly quota remaining: ${aiQuota.scansRemaining} of ${aiQuota.monthlyLimit} scans.`
                      : ""}
                </span>
              </span>
            </label>
          </div>

          <div className="flex items-center justify-between gap-3 pt-1">
            <p className="text-xs text-[#64748B]">
              External university/board databases are not connected.
            </p>
            <button type="submit" disabled={!boardReady || !file || submitting} className="btn-primary">
              {submitting ? "Analyzing..." : "Run Verification"}
            </button>
          </div>
        </form>

        {/* Pre-verification Preview Panel */}
        <div className="lg:col-span-5 card-surface p-6 flex flex-col gap-4">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold text-[#0F2744]">Preview Before Verification</h2>
            {file && (
              <button
                type="button"
                onClick={clearSelectedFile}
                className="text-xs text-[#64748B] hover:text-[#0F2744] inline-flex items-center gap-1"
              >
                <X className="w-3.5 h-3.5" />
                <span>Clear</span>
              </button>
            )}
          </div>

          {!file ? (
            <div className="flex-1 min-h-[260px] rounded-md border border-[#E2E8F0] bg-[#F8FAFC] flex flex-col items-center justify-center p-6 text-center text-sm text-[#64748B]">
              <FileText className="w-8 h-8 text-[#94A3B8] mb-2" aria-hidden="true" />
              <p>Select a document file to inspect its name, size, and preview before analysis.</p>
            </div>
          ) : (
            <div className="space-y-3">
              <div className="p-3 rounded-md bg-[#F8FAFC] border border-[#E2E8F0] text-xs space-y-1">
                <p className="font-medium text-[#0F2744] break-all">{file.name}</p>
                <p className="text-[#475569]">
                  Size: {formatFileSize(file.size)} | Type: {file.type || "Document"}
                </p>
              </div>
              {previewUrl ? (
                <div className="border border-[#E2E8F0] rounded-md overflow-hidden bg-white max-h-[340px] flex items-center justify-center">
                  <img
                    src={previewUrl}
                    alt={`Preview of ${file.name}`}
                    className="max-h-[340px] w-auto object-contain"
                  />
                </div>
              ) : (
                <div className="p-6 rounded-md border border-[#E2E8F0] bg-[#F8FAFC] text-center space-y-2">
                  <FileText className="w-8 h-8 text-[#0F2744] mx-auto" aria-hidden="true" />
                  <p className="text-sm font-medium text-[#0F2744]">PDF Document Ready</p>
                  <p className="text-xs text-[#475569]">
                    Page 1 will be rendered at 220 DPI on the server and its embedded text layer will
                    be compared against Tesseract OCR output.
                  </p>
                </div>
              )}
            </div>
          )}
        </div>
      </section>

      {/* Recent Verification Results */}
      {recentResults.length > 0 && (
        <section className="space-y-3">
          <h2 className="text-lg font-semibold text-[#0F2744]">Recent Verification Results</h2>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {recentResults.map((item) => (
              <div key={item.id} className="card-surface p-5 flex flex-col justify-between gap-3">
                <div className="space-y-2">
                  <StatusBadge status={item.status} label={item.status_label} />
                  <p className="text-sm font-semibold text-[#0F2744] truncate" title={item.original_filename}>
                    {item.original_filename}
                  </p>
                  <p className="text-xs text-[#475569]">
                    {item.board_label || item.document_type_label}
                  </p>
                </div>
                <div className="pt-3 border-t border-[#E2E8F0] flex items-center justify-between text-xs text-[#64748B]">
                  <span>{formatTimestamp(item.created_at)}</span>
                  <Link
                    to={`/verifications/${item.id}`}
                    className="font-medium text-[#1D4ED8] hover:underline inline-flex items-center gap-1"
                  >
                    <span>View Report</span>
                    <Eye className="w-3.5 h-3.5" aria-hidden="true" />
                  </Link>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Full Verification History */}
      <section className="card-surface overflow-hidden">
        <div className="p-5 border-b border-[#E2E8F0] flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-[#0F2744]">Verification History</h2>
            <p className="text-xs text-[#64748B]">
              {history.length} verification record(s) stored in your account.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Filter by document type"
              value={filterType}
              onChange={(e) => setFilterType(e.target.value)}
              className="px-2.5 py-1.5 text-xs rounded-md border border-[#CBD5E1] bg-white"
            >
              <option value="all">All Document Types</option>
              {DOCUMENT_TYPES.map((dt) => (
                <option key={dt.key} value={dt.key}>
                  {dt.label}
                </option>
              ))}
            </select>
            <select
              aria-label="Filter by status"
              value={filterStatus}
              onChange={(e) => setFilterStatus(e.target.value)}
              className="px-2.5 py-1.5 text-xs rounded-md border border-[#CBD5E1] bg-white"
            >
              <option value="all">All Outcomes</option>
              <option value="consistent">Consistent / Exact Match</option>
              <option value="suspicious">Suspicious: Manual Review Required</option>
              <option value="inconclusive">Manual Review Required</option>
            </select>
          </div>
        </div>

        {loadingData ? (
          <div className="p-8 text-sm text-[#64748B]">Loading verification history...</div>
        ) : filteredHistory.length === 0 ? (
          <div className="p-8 text-center text-sm text-[#64748B]">
            {history.length === 0
              ? "No documents have been verified yet. Upload a document above to generate your first screening report."
              : "No records match the selected filters."}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-[#F8FAFC] border-b border-[#E2E8F0] text-xs uppercase text-[#475569]">
                <tr>
                  <th className="px-5 py-3 font-semibold">Document</th>
                  <th className="px-5 py-3 font-semibold">Category / Board</th>
                  <th className="px-5 py-3 font-semibold">Screening Status</th>
                  <th className="px-5 py-3 font-semibold">Flags</th>
                  <th className="px-5 py-3 font-semibold">Analyzed On</th>
                  <th className="px-5 py-3 font-semibold text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {filteredHistory.map((rec) => (
                  <tr key={rec.id} className="hover:bg-[#F8FAFC]">
                    <td className="px-5 py-3.5 font-medium text-[#0F2744] max-w-[220px] truncate" title={rec.original_filename}>
                      {rec.original_filename}
                    </td>
                    <td className="px-5 py-3.5 text-[#334155]">
                      {rec.board_label || rec.document_type_label}
                    </td>
                    <td className="px-5 py-3.5">
                      <StatusBadge status={rec.status} label={rec.status_label} />
                    </td>
                    <td className="px-5 py-3.5 text-[#475569]">{rec.inconsistency_count}</td>
                    <td className="px-5 py-3.5 text-[#475569] whitespace-nowrap">
                      {formatTimestamp(rec.created_at)}
                    </td>
                    <td className="px-5 py-3.5 text-right whitespace-nowrap">
                      <div className="inline-flex items-center gap-2">
                        <Link
                          to={`/verifications/${rec.id}`}
                          className="btn-secondary text-xs py-1.5 px-2.5"
                        >
                          <Eye className="w-3.5 h-3.5" aria-hidden="true" />
                          <span>Report</span>
                        </Link>
                        <button
                          type="button"
                          disabled={deletingId === rec.id}
                          onClick={() => handleDeleteRecord(rec.id)}
                          className="btn-danger text-xs py-1.5 px-2.5"
                          aria-label={`Delete ${rec.original_filename}`}
                        >
                          <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
