"use client";

import React, { useState } from "react";
import { Building2, Layers } from "lucide-react";
import { createDepartment, createCohort, DepartmentItem } from "@/lib/api";
import {
  ActionModal,
  FormActions,
  SelectField,
  TextField,
  TriggerButton,
  useFormSubmit,
} from "@/components/academic-form";

interface Props {
  departments: DepartmentItem[];
}

export default function AcademicStructureActions({ departments }: Props) {
  const [modalType, setModalType] = useState<"DEPT" | "COHORT" | null>(null);
  const { submitting, submit } = useFormSubmit(() => setModalType(null));

  // Department Form
  const [deptCode, setDeptCode] = useState("");
  const [deptName, setDeptName] = useState("");

  // Cohort Form
  const [cohortDeptId, setCohortDeptId] = useState(departments[0]?.id || "");
  const [cohortName, setCohortName] = useState("");
  const [admYear, setAdmYear] = useState(2026);
  const [gradYear, setGradYear] = useState(2030);

  const handleCreateDept = (e: React.FormEvent) =>
    submit(
      e,
      async () => {
        await createDepartment(deptCode, deptName);
        return `Department ${deptCode} created successfully.`;
      },
      "Creation failed: ",
    );

  const handleCreateCohort = (e: React.FormEvent) =>
    submit(
      e,
      async () => {
        await createCohort(cohortDeptId, cohortName, admYear, gradYear);
        return `Cohort ${cohortName} registered successfully.`;
      },
      "Creation failed: ",
    );

  const closeModal = () => setModalType(null);

  return (
    <div className="flex items-center space-x-2">
      <TriggerButton
        variant="secondary"
        icon={<Building2 className="w-3.5 h-3.5 text-institutional-blue" />}
        onClick={() => setModalType("DEPT")}
      >
        Add Department
      </TriggerButton>

      <TriggerButton
        variant="primary"
        icon={<Layers className="w-3.5 h-3.5" />}
        onClick={() => setModalType("COHORT")}
      >
        Add Cohort
      </TriggerButton>

      {/* Department Modal */}
      {modalType === "DEPT" && (
        <ActionModal
          title="Create Academic Department"
          icon={<Building2 className="w-4 h-4 text-institutional-blue" />}
          onClose={closeModal}
          onSubmit={handleCreateDept}
        >
          <TextField
            id="dept-code-input"
            label="Department Code"
            placeholder="e.g. MECH, ECE, CIVIL"
            mono
            value={deptCode}
            onChange={(v) => setDeptCode(v.toUpperCase())}
          />
          <TextField
            id="dept-name-input"
            label="Department Full Name"
            placeholder="e.g. Mechanical Engineering"
            value={deptName}
            onChange={setDeptName}
          />
          <FormActions onCancel={closeModal} submitting={submitting} submitLabel="Create Department" />
        </ActionModal>
      )}

      {/* Cohort Modal */}
      {modalType === "COHORT" && (
        <ActionModal
          title="Register Student Cohort"
          icon={<Layers className="w-4 h-4 text-indigo-600" />}
          onClose={closeModal}
          onSubmit={handleCreateCohort}
          tight
        >
          <SelectField id="cohort-dept-select" label="Department" value={cohortDeptId} onChange={setCohortDeptId}>
            {departments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.code} — {d.name}
              </option>
            ))}
          </SelectField>
          <TextField
            id="cohort-name-input"
            label="Cohort Name"
            placeholder="e.g. CSE-2026-2030"
            mono
            value={cohortName}
            onChange={setCohortName}
          />
          <div className="grid grid-cols-2 gap-3">
            <TextField
              id="adm-year-input"
              label="Admission Year"
              type="number"
              value={admYear}
              onChange={(v) => setAdmYear(Number.parseInt(v, 10) || 2024)}
            />
            <TextField
              id="grad-year-input"
              label="Graduation Year"
              type="number"
              value={gradYear}
              onChange={(v) => setGradYear(Number.parseInt(v, 10) || 2028)}
            />
          </div>
          <FormActions onCancel={closeModal} submitting={submitting} submitLabel="Register Cohort" />
        </ActionModal>
      )}
    </div>
  );
}
