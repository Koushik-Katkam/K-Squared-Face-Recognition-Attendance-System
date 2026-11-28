use std::time::Instant;

struct Lcg(u64);
impl Lcg {
    fn next_f32(&mut self) -> f32 {
        self.0 = self.0.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        let bits = ((self.0 >> 32) as u32) as f32 / (u32::MAX as f32);
        bits * 2.0 - 1.0
    }
}

fn make_unit_vecs(rng: &mut Lcg, n: usize, dim: usize) -> Vec<f32> {
    let mut out = vec![0.0_f32; n * dim];
    for i in 0..n {
        let base = i * dim;
        let mut sq = 0.0_f32;
        for d in 0..dim {
            let v = rng.next_f32();
            out[base + d] = v;
            sq += v * v;
        }
        let inv = if sq > 0.0 { 1.0 / sq.sqrt() } else { 0.0 };
        for d in 0..dim {
            out[base + d] *= inv;
        }
    }
    out
}

fn search_exact_roster_rust(query: &[f32], gallery: &[f32], n: usize, dim: usize) -> (usize, f32, f32) {
    let mut top1_idx = 0usize;
    let mut top1 = f32::NEG_INFINITY;
    let mut top2 = f32::NEG_INFINITY;

    for i in 0..n {
        let row = &gallery[i * dim..(i + 1) * dim];
        let mut dot = 0.0_f32;
        for d in 0..dim {
            dot += row[d] * query[d];
        }
        if dot > top1 {
            top2 = top1;
            top1 = dot;
            top1_idx = i;
        } else if dot > top2 {
            top2 = dot;
        }
    }
    let margin = if n > 1 { top1 - top2 } else { top1 };
    (top1_idx, top1, margin)
}

fn main() {
    let dim = 128usize;
    let num_queries = 20usize;
    let mut rng = Lcg(42);
    let queries = make_unit_vecs(&mut rng, num_queries, dim);

    println!("RUST_COSINE_BENCHMARK (compiled --release, dim=128, 20 queries):");
    for &n in &[50usize, 200, 1000, 5000] {
        let gallery = make_unit_vecs(&mut rng, n, dim);
        let t0 = Instant::now();
        let mut checksum = 0.0_f32;
        for q_idx in 0..num_queries {
            let q = &queries[q_idx * dim..(q_idx + 1) * dim];
            let (_idx, score, margin) = search_exact_roster_rust(q, &gallery, n, dim);
            checksum += score + margin;
        }
        let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
        println!(
            "N={n}: 20 queries total={elapsed_ms:.4}ms avg={:.4}ms/query (checksum={checksum:.3})",
            elapsed_ms / (num_queries as f64)
        );
    }
}
