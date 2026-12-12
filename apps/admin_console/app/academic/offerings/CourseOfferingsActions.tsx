"use client";

import React, { useState } from "react";
import { BookOpen, Plus, UserCheck } from "lucide-react";
import { createOffering, assignFaculty, SubjectOfferingItem } from "@/lib/api";
import {
  ActionModal,
  FormActions,
  SelectField,
  TextField,
  TriggerButton,
  useFormSubmit,
} from "@/components/academic-form";

interface Props {
  offerings: SubjectOfferingItem[];
}

export default function CourseOfferingsActions({ offerings }: Props) {
  const [modalType, setModalType] = useState<"OFFERING" | "ASSIGN" | null>(null);
  const { submitting, submit } = useFormSubmit(() => setModalType(null));

  // Offering form
  const [subjectId, setSubjectId] = useState("");
  const [termId, setTermId] = useState("");
  const [cohortId, setCohortId] = useState("");
  const [section, setSection] = useState("A");

  // Assignment form
  const [assignFacultyId, setAssignFacultyId] = useState("");
  const [assignOfferingId, setAssignOfferingId] = useState(offerings[0]?.id || "");
  const [startDate, setStartDate] = useState(new Date().toISOString().split("T")[0]);
  const [endDate, setEndDate] = useState("2026-12-31");

  const handleCreateOffering = (e: React.FormEvent) =>
    submit(
      e,
      async () => {
        await createOffering(subjectId, termId, cohortId, section);
        return "Course offering registered successfully.";
      },
      "Creation failed: ",
    );

  const handleAssignFaculty = (e: React.FormEvent) =>
    submit(
      e,
      async () => {
        await assignFaculty(assignFacultyId, assignOfferingId, startDate, endDate);
        return "Faculty teaching assignment recorded.";
      },
      "Assignment failed: ",
    );

  const closeModal = () => setModalType(null);

  return (
    <div className="flex items-center space-x-2">
      <TriggerButton
        variant="secondary"
        icon={<UserCheck className="w-3.5 h-3.5 text-institutional-blue" />}
        onClick={() => setModalType("ASSIGN")}
      >
        Assign Faculty
      </TriggerButton>

      <TriggerButton
        variant="primary"
        icon={<Plus className="w-3.5 h-3.5" />}
        onClick={() => setModalType("OFFERING")}
      >
        New Offering
      </TriggerButton>

      {/* New Offering Modal */}
      {modalType === "OFFERING" && (
        <ActionModal
          title="Create Subject Offering"
          icon={<BookOpen className="w-4 h-4 text-institutional-blue" />}
          onClose={closeModal}
          onSubmit={handleCreateOffering}
          tight
        >
          <TextField
            id="offering-subject-id"
            label="Subject ID"
            placeholder="UUID or Subject ID"
            mono
            value={subjectId}
            onChange={setSubjectId}
          />
          <TextField
            id="offering-term-id"
            label="Term ID"
            placeholder="Term ID (e.g., Odd 2026)"
            mono
            value={termId}
            onChange={setTermId}
          />
          <TextField
            id="offering-cohort-id"
            label="Primary Cohort ID"
            placeholder="Cohort ID (e.g. CSE-2023-2027)"
            mono
            value={cohortId}
            onChange={setCohortId}
          />
          <TextField
            id="offering-section"
            label="Section"
            placeholder="Section (e.g., A, B, Joint)"
            value={section}
            onChange={(v) => setSection(v.toUpperCase())}
          />
          <FormActions onCancel={closeModal} submitting={submitting} submitLabel="Create Offering" />
        </ActionModal>
      )}

      {/* Assign Faculty Modal */}
      {modalType === "ASSIGN" && (
        <ActionModal
          title="Assign Teaching Faculty"
          icon={<UserCheck className="w-4 h-4 text-institutional-blue" />}
          onClose={closeModal}
          onSubmit={handleAssignFaculty}
          tight
        >
          <SelectField
            id="assign-offering-select"
            label="Subject Offering"
            value={assignOfferingId}
            onChange={setAssignOfferingId}
          >
            {offerings.map((o) => (
              <option key={o.id} value={o.id}>
                {o.subject_name || o.id} (Sec {o.section})
              </option>
            ))}
          </SelectField>
          <TextField
            id="assign-faculty-id"
            label="Faculty Member ID"
            placeholder="Faculty ID / Employee Code"
            mono
            value={assignFacultyId}
            onChange={setAssignFacultyId}
          />
          <div className="grid grid-cols-2 gap-3">
            <TextField
              id="assign-start-date"
              label="Start Date"
              type="date"
              value={startDate}
              onChange={setStartDate}
            />
            <TextField
              id="assign-end-date"
              label="End Date"
              type="date"
              value={endDate}
              onChange={setEndDate}
            />
          </div>
          <FormActions onCancel={closeModal} submitting={submitting} submitLabel="Record Assignment" />
        </ActionModal>
      )}
    </div>
  );
}
