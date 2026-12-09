# K² FRS — Admin Web Console

Institutional academic administration, student enrollment, and attendance governance portal built on **Next.js 16.5**, **React 19.3**, **TypeScript 7**, and **Tailwind CSS 4**.

---

## Architectural Capabilities

* **Swiss Modernism UI:** Clean, content-focused typographic design without unnecessary gradients or non-standard UI paradigms.
* **Role-Gated & Cookie-Backed Navigation:** Dedicated portals and views for `SUPER_ADMIN`, `ADMIN`, `SUB_ADMIN`, `FACULTY`, `STUDENT`, and `DEVELOPER`, routed through the same-origin `HttpOnly` cookie BFF (`/control-plane/[...segments]`) with non-blocking no-store client fetches.
* **Audit Trail Browser:** Inspects immutable ledger events with biometric crops and embedding vectors redacted for student privacy.
* **Denominator Invariant:** Attendance percentages enforce the strict $\text{attended} / \text{conducted}$ ratio, rendering `N/A` when zero units have been conducted.
* **Enrollment & Biometric Governance:** Dedicated `/enroll`, `/enrollment`, `/admin/enrollment`, `/governance`, `/audit/logs`, `/reports/attendance`, `/roster-preview`, `/pilot`, `/demo`, and `/system/readiness` views.

---

## Local Development

```bash
# Install dependencies
npm ci

# Typecheck TypeScript source
npm run typecheck

# Run lint checks
npm run lint

# Run Node native test suite
npm test

# Run Next.js local development server (http://localhost:3000)
npm run dev

# Compile standalone production build
npm run build
```

