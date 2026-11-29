"use client";

import React, { useEffect, useState, useMemo } from "react";
import Link from "next/link";
import {
  UserPlus,
  Search,
  Filter,
  ShieldAlert,
  Database,
  Camera,
  CheckCircle2,
  Edit3,
  Trash2,
  X,
  ShieldCheck,
  AlertCircle,
  Save,
  UserCheck,
  ImageOff,
} from "lucide-react";
import {
  getStudents,
  updateStudent,
  updateStudentPhoto,
  deleteStudentPhoto,
  deleteStudent,
  getStoredUser,
  StoredAuthUser,
} from "@/lib/api";
import StudentImportButton from "./StudentImportButton";

interface StudentDirectoryRow {
  studentId: string;
  rollNumber: string;
  fullName: string;
  institutionalEmail?: string;
  department: string;
  cohort: string;
  enrollmentStatus: "ACTIVE" | "ON_LEAVE" | "GRADUATED";
  effectiveStartDate: string;
  photoUrl?: string;
  hasBiometrics: boolean;
}

const DEPARTMENTS = ["ALL", "CSD", "CSE", "ECE", "MECH", "EEE", "CIVIL", "IT"];

export default function StudentsDirectoryPage() {
  const [students, setStudents] = useState<StudentDirectoryRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [searchTerm, setSearchTerm] = useState("");
  const [departmentFilter, setDepartmentFilter] = useState("ALL");
  const [currentUser, setCurrentUser] = useState<StoredAuthUser | null>(null);

  // Edit Modal State
  const [editingStudent, setEditingStudent] = useState<StudentDirectoryRow | null>(null);
  const [editFullName, setEditFullName] = useState("");
  const [editRollNumber, setEditRollNumber] = useState("");
  const [editEmail, setEditEmail] = useState("");
  const [editDepartment, setEditDepartment] = useState("CSE");
  const [editAcademicYear, setEditAcademicYear] = useState("2023-2027");
  const [editStatus, setEditStatus] = useState<"ACTIVE" | "ON_LEAVE" | "GRADUATED">("ACTIVE");
  const [savingEdit, setSavingEdit] = useState(false);

  // Change Photo Modal State
  const [changePhotoStudent, setChangePhotoStudent] = useState<StudentDirectoryRow | null>(null);
  const [photoFile, setPhotoFile] = useState<File | null>(null);
  const [photoPreview, setPhotoPreview] = useState<string | null>(null);
  const [uploadingPhoto, setUploadingPhoto] = useState(false);

  // Delete Photo Confirmation Modal State
  const [deletingPhotoStudent, setDeletingPhotoStudent] = useState<StudentDirectoryRow | null>(null);
  const [deletingPhoto, setDeletingPhoto] = useState(false);

  // Delete Student Modal State
  const [deletingStudentTarget, setDeletingStudentTarget] = useState<StudentDirectoryRow | null>(null);
  const [deletingStudent, setDeletingStudent] = useState(false);

  // Feedback Notification
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);

  useEffect(() => {
    const user = getStoredUser();
    setCurrentUser(user);
    void loadDirectory();
  }, []);

  const isPrivilegedAdmin = useMemo(() => {
    return currentUser?.role === "DEVELOPER" || currentUser?.role === "SUPER_ADMIN";
  }, [currentUser]);

  const loadDirectory = async () => {
    setLoading(true);
    try {
      const serverStudents = await getStudents();
      if (!serverStudents) {
        setStudents([]);
        setLoading(false);
        return;
      }

      const rows: StudentDirectoryRow[] = serverStudents.map((s) => ({
        studentId: s.id,
        rollNumber: s.roll_number,
        fullName: s.full_name,
        institutionalEmail: s.institutional_email,
        department: s.department_id || "UNASSIGNED",
        cohort: `Term ${s.current_term || "N/A"}`,
        enrollmentStatus: (s.status as any) || "ACTIVE",
        effectiveStartDate: s.enrollment_date || "",
        photoUrl: undefined,
        hasBiometrics: Boolean(s.consent_signed),
      }));

      setStudents(rows);
    } catch {
      setFeedback({ type: "error", text: "Failed to load student directory from control plane." });
    } finally {
      setLoading(false);
    }
  };

  const filteredStudents = useMemo(() => {
    return students.filter((s) => {
      const matchSearch =
        searchTerm === "" ||
        s.fullName.toLowerCase().includes(searchTerm.toLowerCase()) ||
        s.rollNumber.toLowerCase().includes(searchTerm.toLowerCase()) ||
        (s.institutionalEmail || "").toLowerCase().includes(searchTerm.toLowerCase());

      const matchDept = departmentFilter === "ALL" || s.department.toUpperCase() === departmentFilter.toUpperCase();

      return matchSearch && matchDept;
    });
  }, [students, searchTerm, departmentFilter]);

  const handleOpenEdit = (student: StudentDirectoryRow) => {
    setEditingStudent(student);
    setEditFullName(student.fullName);
    setEditRollNumber(student.rollNumber);
    setEditEmail(student.institutionalEmail || "");
    setEditDepartment(student.department || "CSE");
    setEditAcademicYear("2023-2027");
    setEditStatus(student.enrollmentStatus);
    setFeedback(null);
  };

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingStudent) return;

    setSavingEdit(true);
    setFeedback(null);

    try {
      const res = await updateStudent(editingStudent.studentId, {
        full_name: editFullName.trim(),
        roll_number: editRollNumber.trim(),
        institutional_email: editEmail.trim() || undefined,
        department_code: editDepartment,
        academic_year: editAcademicYear,
        status: editStatus,
      });

      if (res) {
        setStudents((prev) =>
          prev.map((s) =>
            s.studentId === editingStudent.studentId
              ? {
                  ...s,
                  fullName: editFullName.trim(),
                  rollNumber: editRollNumber.trim(),
                  institutionalEmail: editEmail.trim(),
                  department: editDepartment,
                  enrollmentStatus: editStatus,
                }
              : s
          )
        );
        setFeedback({
          type: "success",
          text: `Student record ${editRollNumber} successfully updated by Developer in PostgreSQL database.`,
        });
        setEditingStudent(null);
      } else {
        setFeedback({ type: "error", text: "Failed to update student. Ensure backend service is reachable." });
      }
    } catch (err: any) {
      setFeedback({ type: "error", text: err.message || "Failed to update student record." });
    } finally {
      setSavingEdit(false);
    }
  };

  const handleOpenChangePhoto = (student: StudentDirectoryRow) => {
    setChangePhotoStudent(student);
    setPhotoFile(null);
    setPhotoPreview(student.photoUrl || null);
    setFeedback(null);
  };

  const handlePhotoFileSelected = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files[0]) {
      const file = e.target.files[0];
      setPhotoFile(file);
      setPhotoPreview(URL.createObjectURL(file));
    }
  };

  const handleUploadPhoto = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!changePhotoStudent || !photoFile) return;

    setUploadingPhoto(true);
    setFeedback(null);

    try {
      const res = await updateStudentPhoto(changePhotoStudent.studentId, photoFile);
      if (res && res.success) {
        setStudents((prev) =>
          prev.map((s) =>
            s.studentId === changePhotoStudent.studentId
              ? {
                  ...s,
                  photoUrl: res.cloudinary_photo_url,
                  hasBiometrics: true,
                }
              : s
          )
        );
        setFeedback({
          type: "success",
          text: `Photo uploaded to Cloudinary & multi-model embeddings generated for ${changePhotoStudent.fullName} (${changePhotoStudent.rollNumber}).`,
        });
        setChangePhotoStudent(null);
        setPhotoFile(null);
        setPhotoPreview(null);
      } else {
        setFeedback({ type: "error", text: "Failed to upload photo to Cloudinary." });
      }
    } catch (err: any) {
      setFeedback({ type: "error", text: err.message || "Failed to upload student photo." });
    } finally {
      setUploadingPhoto(false);
    }
  };

  const handleConfirmDeleteStudent = async () => {
    if (!deletingStudentTarget) return;

    setDeletingStudent(true);
    setFeedback(null);

    try {
      const res = await deleteStudent(deletingStudentTarget.studentId);
      if (res && res.success) {
        setStudents((prev) => prev.filter((s) => s.studentId !== deletingStudentTarget.studentId));
        setFeedback({
          type: "success",
          text: `Student ${deletingStudentTarget.fullName} (${deletingStudentTarget.rollNumber}) deleted permanently from database.`,
        });
        setDeletingStudentTarget(null);
      } else {
        setFeedback({ type: "error", text: "Failed to delete student from database." });
      }
    } catch (err: any) {
      setFeedback({ type: "error", text: err.message || "Failed to delete student." });
    } finally {
      setDeletingStudent(false);
    }
  };

  const handleConfirmDeletePhoto = async () => {
    if (!deletingPhotoStudent) return;

    setDeletingPhoto(true);
    setFeedback(null);

    try {
      const res = await deleteStudentPhoto(deletingPhotoStudent.studentId);
      if (res && res.success) {
        setStudents((prev) =>
          prev.map((s) =>
            s.studentId === deletingPhotoStudent.studentId
              ? {
                  ...s,
                  photoUrl: undefined,
                  hasBiometrics: false,
                }
              : s
          )
        );
        setFeedback({
          type: "success",
          text: `Biometric photos and face embeddings for ${deletingPhotoStudent.rollNumber} successfully deleted from database.`,
        });
        setDeletingPhotoStudent(null);
      } else {
        setFeedback({ type: "error", text: "Failed to delete student photo from database." });
      }
    } catch (err: any) {
      setFeedback({ type: "error", text: err.message || "Photo purge failed." });
    } finally {
      setDeletingPhoto(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="font-serif text-2xl font-bold text-institutional-navy">
            Student Directory & Biometric Enrolment Registry
          </h1>
          <p className="text-sm text-institutional-muted">
            Authoritative student registry, registered facial portraits, and multi-model embedding status.
          </p>
        </div>
        <div className="flex items-center space-x-3">
          <div className="flex items-center space-x-1.5 text-xs font-semibold px-3 py-1.5 rounded-full border bg-white shadow-xs">
            <Database className="w-3.5 h-3.5 text-emerald-600" />
            <span className="text-emerald-700 font-mono">LIVE ACADEMIC REGISTRY</span>
          </div>
          <StudentImportButton />
          <Link
            href="/enroll"
            className="inline-flex items-center space-x-2 px-4 py-2 rounded-lg text-sm font-medium bg-institutional-navy text-white hover:bg-institutional-navy/90 transition-colors shadow-xs"
          >
            <UserPlus className="w-4 h-4" />
            <span>Register New Student</span>
          </Link>
        </div>
      </div>

      {/* Privileged Role Banner (UI indicator only; enforced by server RBAC) */}
      {isPrivilegedAdmin ? (
        <div className="bg-emerald-50/90 border-2 border-emerald-500/40 rounded-xl p-4 flex items-start space-x-3 shadow-xs">
          <ShieldCheck className="w-5 h-5 text-emerald-700 flex-shrink-0 mt-0.5" />
          <div className="text-xs text-emerald-950 leading-relaxed flex-1">
            <div className="font-bold text-emerald-900 text-sm flex items-center space-x-2">
              <span>Institutional Super-Admin Registry Controls Active</span>
              <span className="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-emerald-200 text-emerald-900">
                {currentUser?.role}
              </span>
            </div>
            <p className="mt-0.5 text-emerald-800">
              Privileged actions are authorized server-side via JWT role validation (`DEVELOPER` / `SUPER_ADMIN`) with mandatory audit logging.
            </p>
          </div>
        </div>
      ) : (
        <div className="bg-sky-50 border border-sky-200 rounded-xl p-4 flex items-start space-x-3">
          <ShieldAlert className="w-5 h-5 text-institutional-navy flex-shrink-0 mt-0.5" />
          <div className="text-xs text-slate-700 leading-relaxed">
            <span className="font-semibold text-institutional-navy">Academic Authority Principle:</span> Academic enrolment is purely administrative. Attendance proposals never modify student enrolment status or cohort membership.
          </div>
        </div>
      )}

      {/* Feedback Toast */}
      {feedback && (
        <div
          className={`p-3.5 rounded-xl border flex items-center justify-between text-xs font-medium ${
            feedback.type === "success"
              ? "bg-emerald-50 border-emerald-200 text-emerald-800"
              : "bg-red-50 border-red-200 text-red-800"
          }`}
        >
          <div className="flex items-center space-x-2">
            {feedback.type === "success" ? (
              <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
            ) : (
              <AlertCircle className="w-4 h-4 text-red-600 shrink-0" />
            )}
            <span>{feedback.text}</span>
          </div>
          <button
            onClick={() => setFeedback(null)}
            className="text-slate-400 hover:text-slate-600 transition-colors p-1"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Filter / Search Bar */}
      <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-xs flex flex-col md:flex-row items-center justify-between gap-4">
        <div className="flex items-center space-x-3 w-full md:w-96 bg-slate-50 border border-slate-200 px-3 py-2 rounded-xl">
          <Search className="w-4 h-4 text-slate-400 shrink-0" />
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Search student name, roll number, or email..."
            className="w-full text-xs border-none bg-transparent focus:outline-hidden placeholder-slate-400 text-slate-800"
          />
          {searchTerm && (
            <button onClick={() => setSearchTerm("")} className="text-slate-400 hover:text-slate-600">
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        <div className="flex items-center space-x-2 flex-wrap">
          <span className="text-xs font-semibold text-slate-500">Dept:</span>
          <div className="flex space-x-1 overflow-x-auto">
            {DEPARTMENTS.map((dept) => {
              const isSelected = departmentFilter === dept;
              return (
                <button
                  key={dept}
                  type="button"
                  onClick={() => setDepartmentFilter(dept)}
                  className={`px-2.5 py-1 text-xs rounded-lg font-semibold transition-colors ${
                    isSelected
                      ? "bg-institutional-navy text-white"
                      : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                  }`}
                >
                  {dept}
                </button>
              );
            })}
          </div>

          <Link
            href="/demo"
            className="inline-flex items-center space-x-1.5 px-3 py-1.5 border border-emerald-300 rounded-lg text-xs font-semibold text-emerald-800 bg-emerald-50 hover:bg-emerald-100 transition shadow-xs"
          >
            <Camera className="w-3.5 h-3.5 text-emerald-600" />
            <span>Vision Inspector</span>
          </Link>
          <Link
            href="/admin/enrollment"
            className="inline-flex items-center space-x-1.5 px-3 py-1.5 border border-slate-200 rounded-lg text-xs font-medium text-slate-600 hover:bg-slate-50 transition shadow-xs"
          >
            <Filter className="w-3.5 h-3.5" />
            <span>Biometric Queue</span>
          </Link>
        </div>
      </div>

      {/* Student Directory Table */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 border-b border-slate-200 text-[11px] font-bold uppercase tracking-wider text-slate-500">
            <tr>
              <th className="px-6 py-3">Portrait</th>
              <th className="px-6 py-3">Roll Number</th>
              <th className="px-6 py-3">Student Name</th>
              <th className="px-6 py-3">Department</th>
              <th className="px-6 py-3">Biometrics Status</th>
              <th className="px-6 py-3">Lifecycle</th>
              {isPrivilegedAdmin && <th className="px-6 py-3 text-right">Registry Actions</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {loading ? (
              <tr>
                <td colSpan={isPrivilegedAdmin ? 7 : 6} className="px-6 py-12 text-center text-slate-500 text-xs">
                  <div className="flex flex-col items-center justify-center space-y-2">
                    <div className="w-6 h-6 border-2 border-institutional-navy border-t-transparent rounded-full animate-spin" />
                    <span>Loading student records from PostgreSQL database...</span>
                  </div>
                </td>
              </tr>
            ) : filteredStudents.length === 0 ? (
              <tr>
                <td colSpan={isPrivilegedAdmin ? 7 : 6} className="px-6 py-12 text-center text-slate-500 text-xs">
                  No enrolled student records found matching the filter criteria.
                </td>
              </tr>
            ) : (
              filteredStudents.map((student) => (
                <tr key={student.studentId} className="hover:bg-slate-50/80 transition-colors">
                  <td className="px-6 py-3">
                    <div className="relative w-11 h-11 rounded-xl overflow-hidden border border-slate-200 bg-slate-100 flex items-center justify-center shrink-0 shadow-xs">
                      {student.photoUrl ? (
                        <img
                          src={student.photoUrl}
                          alt={student.fullName}
                          className="w-full h-full object-cover"
                        />
                      ) : (
                        <div className="w-full h-full flex items-center justify-center font-bold text-xs text-slate-500 bg-slate-200">
                          {student.fullName.slice(0, 2).toUpperCase()}
                        </div>
                      )}
                    </div>
                  </td>
                  <td className="px-6 py-4 font-mono font-bold text-xs text-institutional-navy">
                    {student.rollNumber}
                  </td>
                  <td className="px-6 py-4">
                    <div className="font-semibold text-slate-900 text-xs">{student.fullName}</div>
                    {student.institutionalEmail && (
                      <div className="text-[11px] text-slate-400 font-mono">{student.institutionalEmail}</div>
                    )}
                  </td>
                  <td className="px-6 py-4 text-slate-600 text-xs">
                    <span className="px-2 py-0.5 rounded font-semibold bg-slate-100 text-slate-700">
                      {student.department}
                    </span>
                  </td>
                  <td className="px-6 py-4">
                    {student.hasBiometrics ? (
                      <span className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-md text-[11px] font-semibold bg-emerald-50 text-emerald-800 border border-emerald-200">
                        <CheckCircle2 className="w-3 h-3 text-emerald-600" />
                        <span>Multi-Model Enrolled</span>
                      </span>
                    ) : (
                      <span className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-md text-[11px] font-medium bg-amber-50 text-amber-800 border border-amber-200">
                        <AlertCircle className="w-3 h-3 text-amber-600" />
                        <span>No Biometrics (Purged)</span>
                      </span>
                    )}
                  </td>
                  <td className="px-6 py-4">
                    <span
                      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                        student.enrollmentStatus === "ACTIVE"
                          ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                          : "bg-slate-100 text-slate-600"
                      }`}
                    >
                      {student.enrollmentStatus}
                    </span>
                  </td>

                  {/* Privileged Registry Controls: Change Photo / Edit Details / Delete Photo / Delete Student */}
                  {isPrivilegedAdmin && (
                    <td className="px-6 py-4 text-right">
                      <div className="inline-flex items-center space-x-1.5">
                        <button
                          type="button"
                          onClick={() => handleOpenChangePhoto(student)}
                          title="Upload official portrait photograph and regenerate biometric feature embeddings"
                          className="inline-flex items-center space-x-1 px-2.5 py-1.5 text-xs font-semibold rounded-lg bg-indigo-50 text-indigo-700 border border-indigo-200 hover:bg-indigo-100 transition-colors shadow-xs"
                        >
                          <Camera className="w-3.5 h-3.5" />
                          <span>Photo</span>
                        </button>

                        <button
                          type="button"
                          onClick={() => handleOpenEdit(student)}
                          title="Rewrite student name, branch, year & roll number in database"
                          className="inline-flex items-center space-x-1 px-2.5 py-1.5 text-xs font-semibold rounded-lg bg-blue-50 text-blue-700 border border-blue-200 hover:bg-blue-100 transition-colors shadow-xs"
                        >
                          <Edit3 className="w-3.5 h-3.5" />
                          <span>Rewrite</span>
                        </button>

                        <button
                          type="button"
                          onClick={() => setDeletingPhotoStudent(student)}
                          disabled={!student.hasBiometrics && !student.photoUrl}
                          title="Delete photo & biometric embeddings from database"
                          className="inline-flex items-center space-x-1 px-2.5 py-1.5 text-xs font-semibold rounded-lg bg-amber-50 text-amber-700 border border-amber-200 hover:bg-amber-100 transition-colors shadow-xs disabled:opacity-30 disabled:pointer-events-none"
                        >
                          <ImageOff className="w-3.5 h-3.5" />
                          <span>Purge Photo</span>
                        </button>

                        <button
                          type="button"
                          onClick={() => setDeletingStudentTarget(student)}
                          title="Permanently delete student record from database"
                          className="inline-flex items-center space-x-1 px-2.5 py-1.5 text-xs font-semibold rounded-lg bg-red-50 text-red-700 border border-red-200 hover:bg-red-100 transition-colors shadow-xs"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          <span>Delete</span>
                        </button>
                      </div>
                    </td>
                  )}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* Edit Student Modal (Developer Exclusive) */}
      {editingStudent && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl max-w-lg w-full p-6 space-y-5 border border-slate-200 shadow-2xl">
            <div className="flex items-center justify-between pb-3 border-b border-slate-200">
              <div className="flex items-center space-x-2">
                <div className="p-2 rounded-lg bg-institutional-navy text-white">
                  <Edit3 className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="font-bold text-base text-institutional-navy">
                    Rewrite Student Database Record
                  </h3>
                  <p className="text-xs text-slate-500 font-mono">
                    Authorized institutional registry update
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setEditingStudent(null)}
                className="text-slate-400 hover:text-slate-600 transition-colors"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handleSaveEdit} className="space-y-4 text-xs">
              <div>
                <label className="block font-bold text-slate-700 uppercase tracking-wider mb-1">
                  Student Full Name (Rewrite)
                </label>
                <input
                  type="text"
                  required
                  value={editFullName}
                  onChange={(e) => setEditFullName(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-300 rounded-xl focus:ring-2 focus:ring-institutional-navy focus:outline-hidden text-sm font-medium"
                />
              </div>

              <div>
                <label className="block font-bold text-slate-700 uppercase tracking-wider mb-1">
                  Roll Number / Student ID
                </label>
                <input
                  type="text"
                  required
                  value={editRollNumber}
                  onChange={(e) => setEditRollNumber(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-300 rounded-xl focus:ring-2 focus:ring-institutional-navy focus:outline-hidden text-sm font-mono font-bold"
                />
              </div>

              <div>
                <label className="block font-bold text-slate-700 uppercase tracking-wider mb-1">
                  Institutional Email
                </label>
                <input
                  type="email"
                  value={editEmail}
                  onChange={(e) => setEditEmail(e.target.value)}
                  placeholder="student@kucet.ac.in"
                  className="w-full px-3 py-2 border border-slate-300 rounded-xl focus:ring-2 focus:ring-institutional-navy focus:outline-hidden text-sm font-mono"
                />
              </div>

              <div className="grid grid-cols-3 gap-3">
                <div>
                  <label className="block font-bold text-slate-700 uppercase tracking-wider mb-1">
                    Branch / Dept
                  </label>
                  <select
                    value={editDepartment}
                    onChange={(e) => setEditDepartment(e.target.value)}
                    className="w-full px-3 py-2 border border-slate-300 rounded-xl focus:ring-2 focus:ring-institutional-navy focus:outline-hidden text-sm bg-white"
                  >
                    {DEPARTMENTS.filter((d) => d !== "ALL").map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block font-bold text-slate-700 uppercase tracking-wider mb-1">
                    Batch / Year
                  </label>
                  <select
                    value={editAcademicYear}
                    onChange={(e) => setEditAcademicYear(e.target.value)}
                    className="w-full px-3 py-2 border border-slate-300 rounded-xl focus:ring-2 focus:ring-institutional-navy focus:outline-hidden text-sm bg-white"
                  >
                    <option value="2023-2027">2023-2027 (3rd Year)</option>
                    <option value="2024-2028">2024-2028 (2nd Year)</option>
                    <option value="2022-2026">2022-2026 (4th Year)</option>
                    <option value="2021-2025">2021-2025 (Graduating)</option>
                  </select>
                </div>

                <div>
                  <label className="block font-bold text-slate-700 uppercase tracking-wider mb-1">
                    Lifecycle Status
                  </label>
                  <select
                    value={editStatus}
                    onChange={(e) => setEditStatus(e.target.value as any)}
                    className="w-full px-3 py-2 border border-slate-300 rounded-xl focus:ring-2 focus:ring-institutional-navy focus:outline-hidden text-sm bg-white"
                  >
                    <option value="ACTIVE">ACTIVE</option>
                    <option value="ON_LEAVE">ON_LEAVE</option>
                    <option value="GRADUATED">GRADUATED</option>
                  </select>
                </div>
              </div>

              <div className="pt-4 border-t border-slate-200 flex items-center justify-end space-x-3">
                <button
                  type="button"
                  onClick={() => setEditingStudent(null)}
                  className="px-4 py-2 border border-slate-300 rounded-xl text-xs font-semibold text-slate-700 hover:bg-slate-50 transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingEdit}
                  className="inline-flex items-center space-x-1.5 px-4 py-2 bg-institutional-navy text-white rounded-xl text-xs font-bold hover:bg-institutional-navy/90 transition-colors shadow-sm disabled:opacity-50"
                >
                  <Save className="w-3.5 h-3.5" />
                  <span>{savingEdit ? "Saving in Database..." : "Commit Changes"}</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Delete Photo Confirmation Modal (Developer Exclusive) */}
      {deletingPhotoStudent && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl max-w-md w-full p-6 space-y-4 border border-slate-200 shadow-2xl">
            <div className="flex items-center space-x-3 text-red-600">
              <div className="p-2 rounded-xl bg-red-100">
                <ImageOff className="w-5 h-5 text-red-600" />
              </div>
              <div>
                <h3 className="font-bold text-base text-slate-900">Delete Photo from Database?</h3>
                <p className="text-xs text-slate-500 font-mono">
                  Permanent deletion of biometric face embeddings
                </p>
              </div>
            </div>

            <div className="p-3 bg-red-50 border border-red-200 rounded-xl text-xs text-red-900 space-y-1">
              <p className="font-semibold">
                Student: {deletingPhotoStudent.fullName} ({deletingPhotoStudent.rollNumber})
              </p>
              <p className="text-red-700 leading-relaxed">
                This will purge all extracted face embedding vectors across Option 1 (512-D), Option 3 (128-D), and Fine-Tuned models from PostgreSQL and clear the reference photo path.
              </p>
            </div>

            <div className="pt-2 flex items-center justify-end space-x-3 text-xs">
              <button
                type="button"
                onClick={() => setDeletingPhotoStudent(null)}
                className="px-4 py-2 border border-slate-300 rounded-xl font-semibold text-slate-700 hover:bg-slate-50 transition-colors"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deletingPhoto}
                onClick={handleConfirmDeletePhoto}
                className="inline-flex items-center space-x-1.5 px-4 py-2 bg-red-600 text-white rounded-xl font-bold hover:bg-red-700 transition-colors shadow-sm disabled:opacity-50"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>{deletingPhoto ? "Deleting from Database..." : "Confirm Delete Photo"}</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Change / Upload Photo Modal (Developer Exclusive) */}
      {changePhotoStudent && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl max-w-md w-full p-6 space-y-5 border border-slate-200 shadow-2xl">
            <div className="flex items-center justify-between pb-3 border-b border-slate-200">
              <div className="flex items-center space-x-2">
                <div className="p-2 rounded-lg bg-indigo-600 text-white">
                  <Camera className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="font-bold text-base text-slate-900">
                    Change Student Photo
                  </h3>
                  <p className="text-xs text-slate-500 font-mono">
                    Uploads portrait & generates biometric feature vectors
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setChangePhotoStudent(null)}
                className="text-slate-400 hover:text-slate-600 transition-colors"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handleUploadPhoto} className="space-y-4 text-xs">
              <div className="text-slate-700 font-medium">
                Student: <span className="font-bold text-slate-900">{changePhotoStudent.fullName}</span> ({changePhotoStudent.rollNumber})
              </div>

              {/* Photo Preview Container */}
              <div className="flex flex-col items-center justify-center p-4 border-2 border-dashed border-slate-300 rounded-xl bg-slate-50">
                {photoPreview ? (
                  <div className="relative w-32 h-36 rounded-xl overflow-hidden border border-slate-300 shadow-sm">
                    <img src={photoPreview} alt="Preview" className="w-full h-full object-cover" />
                  </div>
                ) : (
                  <div className="w-32 h-36 rounded-xl border border-slate-300 bg-slate-100 flex flex-col items-center justify-center text-slate-400">
                    <Camera className="w-8 h-8 mb-1" />
                    <span className="text-[11px]">No Photo Selected</span>
                  </div>
                )}

                <label className="mt-3 inline-flex items-center space-x-2 px-3 py-1.5 bg-institutional-navy text-white text-xs font-semibold rounded-lg cursor-pointer hover:bg-institutional-navy/90 transition-colors">
                  <Camera className="w-3.5 h-3.5" />
                  <span>{photoFile ? "Choose Different File" : "Select Photo File"}</span>
                  <input
                    type="file"
                    accept="image/*"
                    className="hidden"
                    onChange={handlePhotoFileSelected}
                  />
                </label>
                {photoFile && (
                  <span className="mt-1 text-[11px] text-slate-500 font-mono">{photoFile.name}</span>
                )}
              </div>

              <div className="p-3 bg-indigo-50 border border-indigo-200 rounded-xl text-[11px] text-indigo-900 leading-relaxed">
                Submitting updates Cloudinary portrait storage and separately re-extracts embeddings for Option 1 (512-D), Option 3 (128-D), and Fine-Tuned (128-D) models.
              </div>

              <div className="pt-2 flex items-center justify-end space-x-3">
                <button
                  type="button"
                  onClick={() => setChangePhotoStudent(null)}
                  className="px-4 py-2 border border-slate-300 rounded-xl text-xs font-semibold text-slate-700 hover:bg-slate-50 transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={!photoFile || uploadingPhoto}
                  className="inline-flex items-center space-x-1.5 px-4 py-2 bg-indigo-600 text-white rounded-xl text-xs font-bold hover:bg-indigo-700 transition-colors shadow-sm disabled:opacity-50"
                >
                  <Save className="w-3.5 h-3.5" />
                  <span>{uploadingPhoto ? "Uploading & Generating Embeddings..." : "Save New Photo"}</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Delete Student Confirmation Modal (Developer Exclusive) */}
      {deletingStudentTarget && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl max-w-md w-full p-6 space-y-4 border border-slate-200 shadow-2xl">
            <div className="flex items-center space-x-3 text-red-600">
              <div className="p-2 rounded-xl bg-red-100">
                <Trash2 className="w-5 h-5 text-red-600" />
              </div>
              <div>
                <h3 className="font-bold text-base text-slate-900">Delete Student Permanently?</h3>
                <p className="text-xs text-slate-500 font-mono">
                  Permanent removal from PostgreSQL database
                </p>
              </div>
            </div>

            <div className="p-3 bg-red-50 border border-red-200 rounded-xl text-xs text-red-900 space-y-1">
              <p className="font-semibold">
                Student: {deletingStudentTarget.fullName} ({deletingStudentTarget.rollNumber})
              </p>
              <p className="text-red-700 leading-relaxed">
                This will delete the student record, all face embeddings, enrollment submissions, and cohort memberships permanently from database.
              </p>
            </div>

            <div className="pt-2 flex items-center justify-end space-x-3 text-xs">
              <button
                type="button"
                onClick={() => setDeletingStudentTarget(null)}
                className="px-4 py-2 border border-slate-300 rounded-xl font-semibold text-slate-700 hover:bg-slate-50 transition-colors"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deletingStudent}
                onClick={handleConfirmDeleteStudent}
                className="inline-flex items-center space-x-1.5 px-4 py-2 bg-red-600 text-white rounded-xl font-bold hover:bg-red-700 transition-colors shadow-sm disabled:opacity-50"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>{deletingStudent ? "Deleting..." : "Confirm Delete Student"}</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
