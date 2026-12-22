import { useCallback, useEffect, useState } from "react";
import {
  Upload,
  Trash2,
  AlertCircle,
  FileText,
  CheckCircle2,
  Edit3,
  Shield,
  Info,
  X,
} from "lucide-react";
import { apiRequest, uploadWithProgress } from "../api/client";
import ProtectedImage from "../components/ProtectedImage";
import { useAuth } from "../context/AuthContext";
import {
  DOCUMENT_TYPES,
  TENTH_BOARDS,
  formatFileSize,
  formatTimestamp,
  validateSelectedFile,
} from "../utils/uploadValidation";

export default function ReferencesPage() {
  const { user } = useAuth();
  const isAdmin = Boolean(user?.is_admin);

  const [librarySlots, setLibrarySlots] = useState([]);
  const [references, setReferences] = useState([]);
  const [loading, setLoading] = useState(true);
  const [filterType, setFilterType] = useState("all");

  const [documentType, setDocumentType] = useState("10th_marks_card");
  const [board, setBoard] = useState("karnataka_state_board");
  const [institutionName, setInstitutionName] = useState("");
  const [documentVersion, setDocumentVersion] = useState("");
  const [notes, setNotes] = useState("");
  const [isSystemRef, setIsSystemRef] = useState(false);
  const [file, setFile] = useState(null);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");
  const [uploadProgress, setUploadProgress] = useState(0);
  const [submitting, setSubmitting] = useState(false);

  const [selectedPreviewRef, setSelectedPreviewRef] = useState(null);
  const [editingRef, setEditingRef] = useState(null);
  const [editInstitution, setEditInstitution] = useState("");
  const [editVersion, setEditVersion] = useState("");
  const [editNotes, setEditNotes] = useState("");
  const [editFile, setEditFile] = useState(null);
  const [savingEdit, setSavingEdit] = useState(false);

  const requiresBoard = documentType === "10th_marks_card";

  const loadReferences = useCallback(async () => {
    setLoading(true);
    try {
      const [slotsData, refsData] = await Promise.all([
        apiRequest("/api/references/library-status"),
        apiRequest("/api/references"),
      ]);
      setLibrarySlots(slotsData);
      setReferences(refsData);
    } catch (err) {
      setError(err.message || "Failed to load reference documents.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadReferences();
  }, [loadReferences]);

  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  useEffect(() => {
    if (documentType === "10th_marks_card" && !board) {
      setBoard("karnataka_state_board");
    } else if (documentType !== "10th_marks_card") {
      setBoard("");
    }
  }, [documentType, board]);

  const handleFileSelect = (chosen) => {
    setError("");
    setSuccessMsg("");
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      setPreviewUrl(null);
    }
    if (!chosen) {
      setFile(null);
      return;
    }
    const validationErr = validateSelectedFile(chosen);
    if (validationErr) {
      setFile(null);
      setError(validationErr);
      return;
    }
    setFile(chosen);
    if (chosen.type.startsWith("image/")) {
      setPreviewUrl(URL.createObjectURL(chosen));
    }
  };

  const handleUploadReference = async (e) => {
    e.preventDefault();
    setError("");
    setSuccessMsg("");

    if (requiresBoard && !board) {
      setError("Please select a board for 10th Marks Card.");
      return;
    }
    if (institutionName.trim().length < 2) {
      setError("Please enter the institution or board name.");
      return;
    }
    if (documentVersion.trim().length < 1) {
      setError("Please specify a document version or academic year (e.g., 2024-v1).");
      return;
    }
    const fileErr = validateSelectedFile(file);
    if (fileErr) {
      setError(fileErr);
      return;
    }

    const formData = new FormData();
    formData.append("document_type", documentType);
    if (requiresBoard && board) {
      formData.append("board", board);
    }
    formData.append("institution_name", institutionName.trim());
    formData.append("document_version", documentVersion.trim());
    if (notes.trim()) {
      formData.append("notes", notes.trim());
    }
    formData.append("is_system_reference", isAdmin && isSystemRef ? "true" : "false");
    formData.append("file", file);

    setSubmitting(true);
    setUploadProgress(0);
    try {
      const created = await uploadWithProgress("/api/references", formData, (pct) =>
        setUploadProgress(pct)
      );
      await loadReferences();
      setInstitutionName("");
      setDocumentVersion("");
      setNotes("");
      setFile(null);
      if (previewUrl) {
        URL.revokeObjectURL(previewUrl);
        setPreviewUrl(null);
      }
      setSuccessMsg(
        `Reference sample '${created.institution_name} (v${created.document_version})' saved.`
      );
    } catch (err) {
      setError(err.message || "Failed to upload reference sample.");
    } finally {
      setSubmitting(false);
    }
  };

  const openEditModal = (ref) => {
    setEditingRef(ref);
    setEditInstitution(ref.institution_name);
    setEditVersion(ref.document_version);
    setEditNotes(ref.notes || "");
    setEditFile(null);
    setError("");
  };

  const handleReplaceOrUpdate = async (e) => {
    e.preventDefault();
    if (!editingRef) return;
    setError("");

    if (editFile) {
      const fileErr = validateSelectedFile(editFile);
      if (fileErr) {
        setError(fileErr);
        return;
      }
    }

    const formData = new FormData();
    formData.append("institution_name", editInstitution.trim());
    formData.append("document_version", editVersion.trim());
    if (editNotes.trim()) {
      formData.append("notes", editNotes.trim());
    }
    if (editFile) {
      formData.append("file", editFile);
    }

    setSavingEdit(true);
    try {
      const token = localStorage.getItem("proofcheck_access_token");
      const res = await fetch(`/api/references/${editingRef.id}`, {
        method: "PUT",
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: formData,
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || "Failed to update reference.");
      }
      await loadReferences();
      setEditingRef(null);
      setSuccessMsg("Reference sample updated.");
    } catch (err) {
      setError(err.message || "Failed to update reference sample.");
    } finally {
      setSavingEdit(false);
    }
  };

  const handleDeleteReference = async (refId) => {
    if (
      !window.confirm(
        "Delete this reference sample? Existing reports remain, but future checks will not use it."
      )
    ) {
      return;
    }
    try {
      await apiRequest(`/api/references/${refId}`, { method: "DELETE" });
      await loadReferences();
      if (selectedPreviewRef?.id === refId) {
        setSelectedPreviewRef(null);
      }
    } catch (err) {
      setError(err.message || "Could not delete reference sample.");
    }
  };

  const visibleReferences =
    filterType === "all"
      ? references
      : references.filter((r) => r.document_type === filterType);

  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-6 py-8 space-y-8">
      <div>
        <h1 className="text-2xl font-bold text-[#0F2744]">Reference Document Library</h1>
        <p className="text-sm text-[#475569] mt-1">
          Organized original reference samples by document category and issuing board. ProofCheck
          automatically selects the matching reference during verification and never compares across
          unrelated templates or boards.
        </p>
      </div>

      {/* Preloaded System Library Status (6 Categories) */}
      <section className="card-surface p-6 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h2 className="text-lg font-semibold text-[#0F2744]">
              Preloaded Reference Document Library
            </h2>
            <p className="text-xs text-[#64748B]">
              Displays live reference availability across shared system samples and your uploaded
              reference documents. Categories without an accessible sample display
              &quot;Reference Sample Not Available&quot;.
            </p>
          </div>
          {isAdmin ? (
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold px-2.5 py-1 rounded-md bg-[#EFF6FF] text-[#1D4ED8] border border-[#BFDBFE]">
              <Shield className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Administrator Mode</span>
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 text-xs text-[#475569]">
              <Info className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Shared library + your personal reference samples</span>
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {librarySlots.map((slot) => (
            <div
              key={slot.slot_key}
              className="p-4 rounded-md border border-[#E2E8F0] bg-[#F8FAFC] flex flex-col justify-between gap-3"
            >
              <div className="space-y-1.5">
                <div className="flex items-start justify-between gap-2">
                  <h3 className="text-sm font-semibold text-[#0F2744]">{slot.title}</h3>
                </div>
                {slot.available ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="inline-flex items-center gap-1 text-xs font-medium text-[#047857] bg-[#ECFDF5] border border-[#A7F3D0] px-2 py-0.5 rounded-md">
                      <CheckCircle2 className="w-3 h-3" aria-hidden="true" />
                      <span>Reference Sample Available</span>
                    </span>
                    <span className="text-xs text-[#475569]">
                      ({slot.reference_count} file{slot.reference_count > 1 ? "s" : ""})
                    </span>
                  </div>
                ) : (
                  <span className="inline-flex items-center gap-1 text-xs font-medium text-[#B45309] bg-[#FFFBEB] border border-[#FDE68A] px-2 py-0.5 rounded-md">
                    <AlertCircle className="w-3 h-3" aria-hidden="true" />
                    <span>Reference Sample Not Available</span>
                  </span>
                )}
                <p className="text-xs text-[#64748B] font-mono-code break-all">
                  folder: {slot.folder}
                </p>
              </div>

              {slot.references.length > 0 && (
                <ul className="text-xs text-[#334155] space-y-1 pt-2 border-t border-[#E2E8F0]">
                  {slot.references.map((r) => (
                    <li key={r.id} className="truncate">
                      {r.institution_name} (v{r.document_version})
                      {!r.is_system_reference ? " — Personal" : ""}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ))}
        </div>
      </section>

      {/* Upload / Replace / List Section */}
      <section className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <form onSubmit={handleUploadReference} className="lg:col-span-6 card-surface p-6 space-y-4">
          <h2 className="text-lg font-semibold text-[#0F2744]">
            {isAdmin ? "Add Reference Sample (Personal or Preloaded Library)" : "Add Personal Reference Sample"}
          </h2>

          <div>
            <label htmlFor="ref-doc-type" className="block text-sm font-medium text-[#1E293B] mb-1">
              Document Type
            </label>
            <select
              id="ref-doc-type"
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

          {requiresBoard && (
            <div>
              <label htmlFor="ref-board" className="block text-sm font-medium text-[#1E293B] mb-1">
                10th Examination Board
              </label>
              <select
                id="ref-board"
                value={board}
                onChange={(e) => setBoard(e.target.value)}
                className="w-full px-3 py-2 text-sm rounded-md border border-[#CBD5E1] bg-white focus:outline-none focus:ring-2 focus:ring-[#1D4ED8]"
              >
                {TENTH_BOARDS.map((b) => (
                  <option key={b.key} value={b.key}>
                    {b.label}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label htmlFor="ref-inst" className="block text-sm font-medium text-[#1E293B] mb-1">
                Institution / Board Name
              </label>
              <input
                id="ref-inst"
                type="text"
                required
                value={institutionName}
                onChange={(e) => setInstitutionName(e.target.value)}
                placeholder="e.g., CBSE / KSEAB / VTU"
                className="w-full px-3 py-2 text-sm rounded-md border border-[#CBD5E1] bg-white focus:outline-none focus:ring-2 focus:ring-[#1D4ED8]"
              />
            </div>
            <div>
              <label htmlFor="ref-ver" className="block text-sm font-medium text-[#1E293B] mb-1">
                Document Version / Year
              </label>
              <input
                id="ref-ver"
                type="text"
                required
                value={documentVersion}
                onChange={(e) => setDocumentVersion(e.target.value)}
                placeholder="e.g., 2024-Regular"
                className="w-full px-3 py-2 text-sm rounded-md border border-[#CBD5E1] bg-white focus:outline-none focus:ring-2 focus:ring-[#1D4ED8]"
              />
            </div>
          </div>

          <div>
            <label htmlFor="ref-notes" className="block text-sm font-medium text-[#1E293B] mb-1">
              Notes (Optional)
            </label>
            <input
              id="ref-notes"
              type="text"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Layout version notes or expected seal location"
              className="w-full px-3 py-2 text-sm rounded-md border border-[#CBD5E1] bg-white focus:outline-none focus:ring-2 focus:ring-[#1D4ED8]"
            />
          </div>

          {isAdmin && (
            <label className="flex items-center gap-2 text-sm text-[#0F2744] bg-[#EFF6FF] border border-[#BFDBFE] p-3 rounded-md cursor-pointer">
              <input
                type="checkbox"
                checked={isSystemRef}
                onChange={(e) => setIsSystemRef(e.target.checked)}
                className="rounded border-[#CBD5E1]"
              />
              <span>Publish to shared Preloaded Reference Library for all users</span>
            </label>
          )}

          <div>
            <label htmlFor="ref-file" className="block text-sm font-medium text-[#1E293B] mb-1">
              Reference File (PDF, JPG, JPEG, PNG — Max 10 MB)
            </label>
            <input
              id="ref-file"
              type="file"
              accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
              onChange={(e) => handleFileSelect(e.target.files?.[0] || null)}
              className="block w-full text-sm text-[#334155] file:mr-3 file:py-2 file:px-3 file:rounded-md file:border file:border-[#CBD5E1] file:text-xs file:font-medium file:bg-[#F8FAFC] file:text-[#0F2744] hover:file:bg-[#F1F5F9]"
            />
          </div>

          {previewUrl && (
            <div className="border border-[#E2E8F0] rounded-md p-2 bg-[#F8FAFC] max-h-48 overflow-hidden flex justify-center">
              <img src={previewUrl} alt="Reference preview" className="max-h-44 object-contain" />
            </div>
          )}

          {error && (
            <div className="p-3 rounded-md bg-[#FEF2F2] border border-[#FECACA] text-sm text-[#B91C1C] flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          {successMsg && (
            <div className="p-3 rounded-md bg-[#ECFDF5] border border-[#A7F3D0] text-sm text-[#047857] flex items-start gap-2">
              <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{successMsg}</span>
            </div>
          )}

          {submitting && (
            <div className="space-y-1">
              <div className="flex justify-between text-xs text-[#475569]">
                <span>Indexing reference sample...</span>
                <span>{uploadProgress}%</span>
              </div>
              <div className="w-full h-2 bg-[#E2E8F0] rounded-sm overflow-hidden">
                <div className="h-full bg-[#0F2744]" style={{ width: `${uploadProgress}%` }} />
              </div>
            </div>
          )}

          <button type="submit" disabled={submitting} className="btn-primary w-full">
            <Upload className="w-4 h-4" aria-hidden="true" />
            <span>{submitting ? "Uploading & Indexing..." : "Save Reference Sample"}</span>
          </button>
        </form>

        {/* Accessible References List */}
        <div className="lg:col-span-6 card-surface p-6 space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <h2 className="text-lg font-semibold text-[#0F2744]">
              Available References ({visibleReferences.length})
            </h2>
            <select
              aria-label="Filter references by document type"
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
          </div>

          {loading ? (
            <p className="text-sm text-[#64748B]">Loading references...</p>
          ) : visibleReferences.length === 0 ? (
            <div className="p-6 rounded-md border border-[#E2E8F0] bg-[#F8FAFC] text-center text-sm text-[#64748B]">
              <FileText className="w-7 h-7 text-[#94A3B8] mx-auto mb-2" aria-hidden="true" />
              <p>Reference Sample Not Available for this filter.</p>
            </div>
          ) : (
            <div className="space-y-3 max-h-[540px] overflow-y-auto pr-1">
              {visibleReferences.map((ref) => {
                const canModify = ref.is_system_reference ? isAdmin : true;
                return (
                  <div
                    key={ref.id}
                    className="p-4 rounded-md border border-[#E2E8F0] bg-[#F8FAFC] space-y-2"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-semibold text-[#1D4ED8]">
                            {ref.board_label || ref.document_type_label}
                          </span>
                          {ref.is_system_reference && (
                            <span className="text-[11px] font-medium px-1.5 py-0.5 rounded bg-[#0F2744] text-white">
                              Preloaded Library
                            </span>
                          )}
                        </div>
                        <h3 className="text-sm font-semibold text-[#0F2744] mt-0.5">
                          {ref.institution_name} — v{ref.document_version}
                        </h3>
                        <p className="text-xs text-[#475569] mt-0.5">
                          {ref.original_filename} ({formatFileSize(ref.file_size)})
                        </p>
                      </div>
                      <div className="flex items-center gap-1.5">
                        {ref.preview_url && (
                          <button
                            type="button"
                            onClick={() =>
                              setSelectedPreviewRef(selectedPreviewRef?.id === ref.id ? null : ref)
                            }
                            className="btn-secondary text-xs py-1 px-2"
                          >
                            {selectedPreviewRef?.id === ref.id ? "Hide" : "Preview"}
                          </button>
                        )}
                        {canModify && (
                          <>
                            <button
                              type="button"
                              onClick={() => openEditModal(ref)}
                              className="btn-secondary text-xs py-1 px-2"
                              aria-label={`Edit or replace ${ref.institution_name}`}
                            >
                              <Edit3 className="w-3.5 h-3.5" aria-hidden="true" />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDeleteReference(ref.id)}
                              className="btn-danger text-xs py-1 px-2"
                              aria-label={`Delete reference ${ref.institution_name}`}
                            >
                              <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                            </button>
                          </>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-3 text-xs text-[#64748B]">
                      <span>OCR: {ref.ocr_engine_status}</span>
                      <span>QR/Barcodes: {ref.qr_payloads?.length || 0}</span>
                      <span>Added: {formatTimestamp(ref.created_at)}</span>
                    </div>

                    {selectedPreviewRef?.id === ref.id && ref.preview_url && (
                      <div className="pt-2 border-t border-[#E2E8F0]">
                        <ProtectedImage
                          src={ref.preview_url}
                          alt={`Reference sample ${ref.institution_name}`}
                          className="max-h-64 w-auto mx-auto rounded-md border border-[#CBD5E1]"
                        />
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </section>

      {/* Replace / Update Modal */}
      {editingRef && (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <form
            onSubmit={handleReplaceOrUpdate}
            className="bg-white rounded-md border border-[#CBD5E1] max-w-md w-full p-6 space-y-4 shadow-lg"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-[#0F2744]">
                Update or Replace Reference Sample
              </h3>
              <button
                type="button"
                onClick={() => setEditingRef(null)}
                className="text-[#64748B] hover:text-[#0F2744]"
                aria-label="Close update modal"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div>
              <label className="block text-xs font-medium text-[#1E293B] mb-1">
                Institution / Board Name
              </label>
              <input
                type="text"
                required
                value={editInstitution}
                onChange={(e) => setEditInstitution(e.target.value)}
                className="w-full px-3 py-2 text-sm rounded-md border border-[#CBD5E1]"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-[#1E293B] mb-1">
                Document Version
              </label>
              <input
                type="text"
                required
                value={editVersion}
                onChange={(e) => setEditVersion(e.target.value)}
                className="w-full px-3 py-2 text-sm rounded-md border border-[#CBD5E1]"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-[#1E293B] mb-1">Notes</label>
              <input
                type="text"
                value={editNotes}
                onChange={(e) => setEditNotes(e.target.value)}
                className="w-full px-3 py-2 text-sm rounded-md border border-[#CBD5E1]"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-[#1E293B] mb-1">
                Replace File (Optional — PDF, JPG, JPEG, PNG, max 10 MB)
              </label>
              <input
                type="file"
                accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
                onChange={(e) => setEditFile(e.target.files?.[0] || null)}
                className="block w-full text-xs text-[#334155]"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setEditingRef(null)}
                className="btn-secondary text-sm"
              >
                Cancel
              </button>
              <button type="submit" disabled={savingEdit} className="btn-primary text-sm">
                {savingEdit ? "Saving..." : "Save Changes"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
