//! Pure half-open `[start_min, end_min)` timetable conflict detection.

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TimetableSlot {
    pub slot_id: String,
    pub day: u8,
    pub start_min: u16,
    pub end_min: u16,
    pub resource_id: String,
}

/// Returns true iff two valid half-open intervals on the same day & resource strictly overlap.
#[inline]
pub fn slots_overlap(a: &TimetableSlot, b: &TimetableSlot) -> bool {
    if a.day != b.day || a.resource_id != b.resource_id {
        return false;
    }
    if a.start_min >= a.end_min || b.start_min >= b.end_min {
        return false;
    }
    a.start_min < b.end_min && b.start_min < a.end_min
}

/// Detects all conflicting slot-ID pairs `(slot_a, slot_b)` sorted lexicographically.
pub fn find_conflicts(slots: &[TimetableSlot]) -> Vec<(String, String)> {
    let mut conflicts: Vec<(String, String)> = Vec::new();
    for i in 0..slots.len() {
        for j in (i + 1)..slots.len() {
            if slots_overlap(&slots[i], &slots[j]) {
                let (a, b) = if slots[i].slot_id <= slots[j].slot_id {
                    (&slots[i].slot_id, &slots[j].slot_id)
                } else {
                    (&slots[j].slot_id, &slots[i].slot_id)
                };
                conflicts.push((a.clone(), b.clone()));
            }
        }
    }
    conflicts.sort();
    conflicts
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn golden_timetable_vectors() {
        let s1 = TimetableSlot { slot_id: "A".into(), day: 1, start_min: 540, end_min: 600, resource_id: "R101".into() };
        let s2 = TimetableSlot { slot_id: "B".into(), day: 1, start_min: 570, end_min: 630, resource_id: "R101".into() };
        let s3 = TimetableSlot { slot_id: "B".into(), day: 1, start_min: 600, end_min: 660, resource_id: "R101".into() };
        let s4 = TimetableSlot { slot_id: "B".into(), day: 1, start_min: 540, end_min: 600, resource_id: "R102".into() };
        assert_eq!(find_conflicts(&[s1.clone(), s2]), vec![("A".into(), "B".into())]);
        assert!(find_conflicts(&[s1.clone(), s3]).is_empty());
        assert!(find_conflicts(&[s1, s4]).is_empty());
    }
}

#[cfg(kani)]
mod kani_proofs {
    use super::*;

    #[kani::proof]
    fn proof_overlap_is_symmetric_and_respects_half_open_boundary() {
        let s1: u16 = kani::any();
        let e1: u16 = kani::any();
        let s2: u16 = kani::any();
        let e2: u16 = kani::any();
        let a = TimetableSlot { slot_id: "A".into(), day: 1, start_min: s1, end_min: e1, resource_id: "R".into() };
        let b = TimetableSlot { slot_id: "B".into(), day: 1, start_min: s2, end_min: e2, resource_id: "R".into() };
        assert_eq!(slots_overlap(&a, &b), slots_overlap(&b, &a));
        if e1 == s2 && s1 < e1 && s2 < e2 {
            assert!(!slots_overlap(&a, &b));
        }
    }
}
