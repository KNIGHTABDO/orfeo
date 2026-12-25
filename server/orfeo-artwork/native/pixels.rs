//! Hot path between Skia (opaque RGBA) and the encoder. BT.601 studio range.
//! One pass per pair of rows. Average all four pixels BEFORE rounding chroma.
//! No frame allocations or architecture-specific library dependencies.
fn convert(src: &[u8], dst: &mut [u8], width: usize, height: usize) {
    let (y, uv) = dst.split_at_mut(width * height);
    for ((rows, luma), chroma) in src
        .chunks_exact(8 * width)
        .zip(y.chunks_exact_mut(2 * width))
        .zip(uv.chunks_exact_mut(width))
    {
        let (a, b) = rows.split_at(width * 4);
        let (ya, yb) = luma.split_at_mut(width);
        for i in 0..width / 2 {
            let mut sum = [0i32; 3];
            for (row, line) in [(a, &mut *ya), (b, &mut *yb)] {
                for j in 0..2 {
                    let x = 2 * i + j;
                    let r = row[4 * x] as i32;
                    let g = row[4 * x + 1] as i32;
                    let b = row[4 * x + 2] as i32;
                    line[x] = (16 + ((8414 * r + 16519 * g + 3208 * b + 16384) >> 15)) as u8;
                    sum[0] += r;
                    sum[1] += g;
                    sum[2] += b;
                }
            }
            let [r, g, b] = sum;
            chroma[2 * i] = (128 + ((-4857 * r - 9535 * g + 14392 * b + 65536) >> 17)) as u8;
            chroma[2 * i + 1] = (128 + ((14392 * r - 12052 * g - 2340 * b + 65536) >> 17)) as u8;
        }
    }
}

/// # Safety
/// Input and output are disjoint Node buffers, valid for their stated lengths
/// for the duration of this synchronous call. Neither pointer is retained.
#[no_mangle]
pub unsafe extern "C" fn nv12(
    src: *const u8,
    len: usize,
    dst: *mut u8,
    capacity: usize,
    w: usize,
    h: usize,
) -> bool {
    if w == 0
        || h == 0
        || w > 8192
        || h > 8192
        || (w | h) & 1 != 0
        || len != 4 * w * h
        || capacity != 3 * w * h / 2
        || src.is_null()
        || dst.is_null()
    {
        return false;
    }
    convert(
        std::slice::from_raw_parts(src, len),
        std::slice::from_raw_parts_mut(dst, capacity),
        w,
        h,
    );
    true
}

#[test]
fn levels_and_subsampling() {
    for (pixel, expected) in [
        ([255, 255, 255, 255], [235, 128, 128]),
        ([0, 0, 0, 255], [16, 128, 128]),
        ([255, 0, 0, 255], [81, 90, 240]),
    ] {
        let mut dst = [0; 6];
        convert(&pixel.repeat(4), &mut dst, 2, 2);
        assert_eq!([dst[0], dst[4], dst[5]], expected);
    }
    let mut dst = [0; 6];
    convert(
        &[255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 0, 0, 0, 255],
        &mut dst,
        2,
        2,
    );
    assert_eq!(dst, [81, 145, 41, 16, 128, 128]);
}
