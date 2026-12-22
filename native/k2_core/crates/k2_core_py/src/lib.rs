//! Thin PyO3 wrapper around the pure safe `k2_core_lib` crate.

use k2_core_lib::embedding::validate_unit_embedding;
use k2_core_lib::fusion::fuse_scores;
use k2_core_lib::reconcile::{reconcile_candidates, MatchCandidate};
use k2_core_lib::search::{search_exact_roster, search_exact_roster_batch};
use k2_core_lib::timetable::{find_conflicts, TimetableSlot};
use numpy::{IntoPyArray, PyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

#[pyfunction]
fn py_validate_unit_embedding(vec: Vec<f32>, expected_dim: usize, norm_tol: f32) -> PyResult<bool> {
    match validate_unit_embedding(&vec, expected_dim, norm_tol) {
        Ok(()) => Ok(true),
        Err(_) => Ok(false),
    }
}

#[pyfunction]
fn py_fuse_scores(score_a: f32, score_b: f32, weight_a: f32, weight_b: f32) -> PyResult<f32> {
    fuse_scores(score_a, score_b, weight_a, weight_b).map_err(PyValueError::new_err)
}

#[pyfunction]
fn py_search_exact_roster(query: Vec<f32>, gallery_flat: Vec<f32>, n: usize, dim: usize) -> PyResult<(usize, f32, f32)> {
    search_exact_roster(&query, &gallery_flat, n, dim).map_err(PyValueError::new_err)
}

/// Validates that a NumPy `float32` array is C-contiguous and properly aligned for `&[f32]`
/// BEFORE invoking `rust-numpy 0.24`'s `as_slice()` (which otherwise skips alignment checks).
fn validate_f32_alignment_and_contiguity<'py>(arr: &PyReadonlyArray2<'py, f32>, label: &str) -> PyResult<()> {
    if !arr.is_c_contiguous() {
        return Err(PyValueError::new_err(format!("{label} array must be C-contiguous float32")));
    }
    let aligned: bool = arr.as_any().getattr("flags")?.getattr("aligned")?.extract()?;
    if !aligned {
        return Err(PyValueError::new_err(format!("{label} array must be aligned for float32")));
    }
    // Check actual backing data pointer alignment directly as defense-in-depth.
    let ptr_addr: usize = arr
        .as_any()
        .getattr("__array_interface__")?
        .get_item("data")?
        .get_item(0)?
        .extract()?;
    if ptr_addr % std::mem::align_of::<f32>() != 0 {
        return Err(PyValueError::new_err(format!(
            "{label} array backing pointer is not {}-byte aligned for float32",
            std::mem::align_of::<f32>()
        )));
    }
    Ok(())
}

/// Walks the NumPy `.base` chain (bounded to 16 hops) under `strict_readonly=True` to catch
/// read-only views aliasing a writable ancestor `ndarray` or an opaque non-ndarray buffer.
/// Note: this only catches Python/NumPy-tracked writability — it CANNOT prove immutability
/// against external non-Python mutators (mmap, shared_memory, DMA, or GIL-releasing C threads).
fn assert_no_writeable_flags_or_base<'py>(arr: &PyReadonlyArray2<'py, f32>, label: &str) -> PyResult<()> {
    let mut cur = arr.as_any().clone();
    for _ in 0..16 {
        let Ok(flags) = cur.getattr("flags") else {
            return Err(PyValueError::new_err(format!(
                "strict_readonly=True rejected {label} because backing object has no NumPy read-only flags"
            )));
        };
        let writeable: bool = flags.getattr("writeable")?.extract()?;
        if writeable {
            return Err(PyValueError::new_err(format!(
                "strict_readonly=True rejected {label} because it or an ancestor NumPy base array is writeable"
            )));
        }
        let base = cur.getattr("base")?;
        if base.is_none() {
            return Ok(());
        }
        cur = base;
    }
    Err(PyValueError::new_err(format!(
        "strict_readonly=True rejected {label} because NumPy base chain exceeded 16 hops"
    )))
}

/// EXPERIMENTAL ONLY — NOT FOR PRODUCTION (NumPy BLAS remains the production cosine-search baseline).
/// Batched roster search over C-contiguous, aligned `float32` NumPy arrays.
///
/// Soundness & buffer-ownership contract:
/// - **Neither `flags.writeable == False` nor holding the GIL alone guarantees immutable backing
///   storage.** External non-Python writers (e.g. `mmap`, `multiprocessing.shared_memory`, DMA,
///   or C/C++/CUDA threads that run outside the GIL) can mutate backing buffers concurrently.
/// - `copy_if_writable=True` (default): immediately snapshots both arrays into private Rust-owned
///   `Vec<f32>` buffers before calling `py.allow_threads`, preventing Python-side and post-snapshot
///   aliasing races. Callers must still ensure no concurrent non-Python writer mutates the input
///   buffers during the snapshot copy itself.
/// - `copy_if_writable=False`: experimental borrowed-slice mode that skips input snapshot copies
///   and runs without calling `py.allow_threads`. Holding the GIL alone does NOT make the backing
///   storage immutable; callers MUST independently guarantee no concurrent writer mutates the
///   buffers for the entire duration of the call.
/// - `strict_readonly=True`: additionally rejects writeable views, read-only views backed by a
///   writeable NumPy `.base` chain (up to 16 hops), or opaque non-ndarray backing objects. This
///   catches Python/NumPy-tracked writability only and is NOT a proof against foreign mutators.
#[pyfunction]
#[pyo3(signature = (queries, gallery, strict_readonly=false, copy_if_writable=true))]
fn py_search_exact_roster_batch_numpy<'py>(
    py: Python<'py>,
    queries: PyReadonlyArray2<'py, f32>,
    gallery: PyReadonlyArray2<'py, f32>,
    strict_readonly: bool,
    copy_if_writable: bool,
) -> PyResult<(Bound<'py, PyArray1<usize>>, Bound<'py, PyArray1<f32>>, Bound<'py, PyArray1<f32>>)> {
    let q_shape = queries.shape();
    let g_shape = gallery.shape();
    let (q_count, q_dim) = (q_shape[0], q_shape[1]);
    let (n, g_dim) = (g_shape[0], g_shape[1]);
    if q_dim != g_dim {
        return Err(PyValueError::new_err("query and gallery embedding dimensions must match"));
    }
    validate_f32_alignment_and_contiguity(&queries, "queries")?;
    validate_f32_alignment_and_contiguity(&gallery, "gallery")?;
    if strict_readonly {
        assert_no_writeable_flags_or_base(&queries, "queries")?;
        assert_no_writeable_flags_or_base(&gallery, "gallery")?;
    }
    let q_slice = queries
        .as_slice()
        .map_err(|_| PyValueError::new_err("queries array must be C-contiguous float32"))?;
    let g_slice = gallery
        .as_slice()
        .map_err(|_| PyValueError::new_err("gallery array must be C-contiguous float32"))?;

    let (idx, scores, margins) = if copy_if_writable {
        // Snapshot into private Rust-owned storage before releasing the GIL, eliminating
        // Python-side and post-snapshot aliasing races. (Callers must still prevent foreign
        // non-Python concurrent writes during this copy.)
        let q_owned: Vec<f32> = q_slice.to_vec();
        let g_owned: Vec<f32> = g_slice.to_vec();
        py.allow_threads(|| search_exact_roster_batch(&q_owned, q_count, &g_owned, n, g_dim))
            .map_err(PyValueError::new_err)?
    } else {
        // Experimental borrowed-slice mode: does NOT release the GIL, but holding the GIL alone
        // does NOT prevent external/non-Python concurrent mutation of the backing buffer.
        search_exact_roster_batch(q_slice, q_count, g_slice, n, g_dim).map_err(PyValueError::new_err)?
    };
    Ok((idx.into_pyarray(py), scores.into_pyarray(py), margins.into_pyarray(py)))
}

#[pyfunction]
fn py_reconcile_candidates(
    candidates: Vec<(String, f32, usize, usize)>,
    min_score: f32,
) -> PyResult<Vec<(String, f32, usize, usize)>> {
    let parsed = candidates
        .into_iter()
        .map(|(student_id, score, photo_index, face_index)| MatchCandidate {
            student_id,
            score,
            photo_index,
            face_index,
        })
        .collect();
    let out = reconcile_candidates(parsed, min_score)
        .into_iter()
        .map(|c| (c.student_id, c.score, c.photo_index, c.face_index))
        .collect();
    Ok(out)
}

#[pyfunction]
fn py_find_timetable_conflicts(slots: Vec<(String, u8, u16, u16, String)>) -> PyResult<Vec<(String, String)>> {
    let parsed: Vec<TimetableSlot> = slots
        .into_iter()
        .map(|(slot_id, day, start_min, end_min, resource_id)| TimetableSlot {
            slot_id,
            day,
            start_min,
            end_min,
            resource_id,
        })
        .collect();
    Ok(find_conflicts(&parsed))
}

#[pymodule]
fn k2_core_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(py_validate_unit_embedding, m)?)?;
    m.add_function(wrap_pyfunction!(py_fuse_scores, m)?)?;
    m.add_function(wrap_pyfunction!(py_search_exact_roster, m)?)?;
    m.add_function(wrap_pyfunction!(py_search_exact_roster_batch_numpy, m)?)?;
    m.add_function(wrap_pyfunction!(py_reconcile_candidates, m)?)?;
    m.add_function(wrap_pyfunction!(py_find_timetable_conflicts, m)?)?;
    Ok(())
}
