#![forbid(unsafe_code)]
//! Pure safe Rust decision core for K²-FRS.
//! Contains zero network, database, or platform I/O dependencies so the exact same logic
//! can be shared across Python (PyO3), Flutter/Dart (FFI), and bounded verification (Kani).

pub mod embedding;
pub mod fusion;
pub mod reconcile;
pub mod search;
pub mod timetable;
