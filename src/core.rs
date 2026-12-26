use ab_glyph::{FontArc, PxScale};
use anyhow::{anyhow, Context, Result};
use image::{imageops::FilterType, DynamicImage, ImageFormat, Rgb, RgbImage};
use imageproc::drawing::draw_text_mut;
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::OnceLock,
};

pub const CHARSETS: [(&str, &str); 7] = [
    (
        "Standard",
        "$@B%8&WM#*oahkbdpqwmZO0QLCJUYXzcvunxrjft/\\|()1{}[]?-_+~<>i!lI;:,\"^`'. ",
    ),
    ("Classic", "@%#*+=-:. "),
    ("Blocks", " .:-=+*#%@"),
    (
        "Detailed",
        "M8WQO0GKZYXJVLcftij1xvqpnmlharkdpgPDbUyCAFTESRHz43o9e6s2750-3><}{]/\\|?*+;:,.^_`~'\"!()i ",
    ),
    ("Simple", "#+-. "),
    ("Binary", "01"),
    ("Braille-ish", "@#S%?*+;:,. "),
];

#[derive(Clone, PartialEq)]
pub struct Params {
    pub charset: usize,
    pub cols: u32,
    pub aspect: f32,
    pub brightness: f32,
    pub contrast: f32,
    pub invert: bool,
    pub edges: bool,
    pub color: bool,
    pub background: [u8; 3],
    pub foreground: [u8; 3],
}

impl Default for Params {
    fn default() -> Self {
        Self {
            charset: 0,
            cols: 120,
            aspect: 0.55,
            brightness: 1.0,
            contrast: 1.0,
            invert: false,
            edges: false,
            color: true,
            background: [0, 0, 0],
            foreground: [240, 240, 240],
        }
    }
}

#[derive(Clone)]
pub struct TextLayer {
    pub text: String,
    pub x: f32,
    pub y: f32,
    pub size: f32,
    pub color: [u8; 3],
    pub enabled: bool,
    pub outline: bool,
}

#[derive(Clone)]
pub struct AsciiFrame {
    pub rows: Vec<String>,
    pub colors: Option<Vec<Vec<[u8; 3]>>>,
}

pub struct DecodedVideo {
    pub frames: Vec<AsciiFrame>,
    pub size: (u32, u32),
    pub fps: f32,
}

pub fn convert(image: &DynamicImage, params: &Params) -> AsciiFrame {
    let (width, height) = (image.width().max(1), image.height().max(1));
    let cols = params.cols.max(8);
    let rows = (cols as f64 * height as f64 / width as f64 / params.aspect.max(0.1) as f64)
        .round()
        .max(4.0) as u32;
    let small = image
        .resize_exact(cols, rows, FilterType::Triangle)
        .to_rgb8();
    let chars = CHARSETS[params.charset.min(CHARSETS.len() - 1)]
        .1
        .as_bytes();
    let mut gray = vec![vec![0f32; cols as usize]; rows as usize];
    for y in 0..rows {
        for x in 0..cols {
            let p = small.get_pixel(x, y).0;
            let luma = (0.2126 * p[0] as f32 + 0.7152 * p[1] as f32 + 0.0722 * p[2] as f32 - 127.5)
                * params.contrast
                + 127.5;
            gray[y as usize][x as usize] = (luma * params.brightness).clamp(0.0, 255.0);
        }
    }
    if params.edges {
        let original = gray.clone();
        let mut max = 1.0f32;
        for y in 0..rows as usize {
            for x in 0..cols as usize {
                let gx = if x > 0 {
                    original[y][x] - original[y][x - 1]
                } else {
                    0.0
                };
                let gy = if y > 0 {
                    original[y][x] - original[y - 1][x]
                } else {
                    0.0
                };
                gray[y][x] = (gx * gx + gy * gy).sqrt();
                max = max.max(gray[y][x]);
            }
        }
        for row in &mut gray {
            for value in row {
                *value = 255.0 - *value / max * 255.0;
            }
        }
    }

    let mut output = Vec::with_capacity(rows as usize);
    let mut colors = params.color.then(|| Vec::with_capacity(rows as usize));
    for (y, gray_row) in gray.iter().enumerate() {
        let mut line = String::with_capacity(cols as usize);
        let mut color_row = Vec::with_capacity(cols as usize);
        for (x, gray_value) in gray_row.iter().enumerate() {
            let light = gray_value / 255.0;
            let mut index = (light * (chars.len() - 1) as f32) as usize;
            if params.invert {
                index = chars.len() - 1 - index;
            }
            line.push(chars[index] as char);
            if params.color {
                let pixel = small.get_pixel(x as u32, y as u32).0;
                let symbol_light = index as f32 / (chars.len() - 1).max(1) as f32;
                let scale = (symbol_light / light.max(0.001)).clamp(0.0, 1.6);
                color_row.push([
                    (pixel[0] as f32 * scale).clamp(0.0, 255.0) as u8,
                    (pixel[1] as f32 * scale).clamp(0.0, 255.0) as u8,
                    (pixel[2] as f32 * scale).clamp(0.0, 255.0) as u8,
                ]);
            }
        }
        output.push(line);
        if let Some(all) = &mut colors {
            all.push(color_row);
        }
    }
    AsciiFrame {
        rows: output,
        colors,
    }
}

fn font() -> Result<FontArc> {
    static FONT: OnceLock<Option<FontArc>> = OnceLock::new();
    let font = FONT.get_or_init(|| {
        let candidates = [
            PathBuf::from("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
            PathBuf::from("/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf"),
            PathBuf::from("/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"),
        ];
        let bundled = std::env::var("APPDIR").ok().map(|root| {
            PathBuf::from(root).join("usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")
        });
        candidates
            .into_iter()
            .chain(bundled)
            .filter_map(|path| fs::read(path).ok())
            .find_map(|bytes| FontArc::try_from_vec(bytes).ok())
    });
    font.clone()
        .ok_or_else(|| anyhow!("Не найден моноширинный шрифт DejaVu Sans Mono или Liberation Mono"))
}

pub fn render(
    frame: &AsciiFrame,
    params: &Params,
    layers: &[TextLayer],
    pixel_size: u32,
) -> Result<RgbImage> {
    let font = font()?;
    let columns = frame
        .rows
        .iter()
        .map(String::len)
        .max()
        .unwrap_or(120)
        .max(1);
    let line_height = pixel_size.max(1) + 2;
    let char_width = (pixel_size as f32 * 0.62).round().max(1.0) as u32;
    let (width, height) = if frame.rows.is_empty() {
        (960, 540)
    } else {
        let width = (columns as u64)
            .checked_mul(char_width as u64)
            .and_then(|value| value.checked_add(8))
            .and_then(|value| u32::try_from(value).ok())
            .context("Ширина итогового изображения превышает форматный предел")?;
        let height = (frame.rows.len() as u64)
            .checked_mul(line_height as u64)
            .and_then(|value| value.checked_add(8))
            .and_then(|value| u32::try_from(value).ok())
            .context("Высота итогового изображения превышает форматный предел")?;
        (width, height)
    };
    let mut image = RgbImage::from_pixel(width, height, Rgb(params.background));
    let scale = PxScale::from(pixel_size.max(1) as f32);
    for (y, line) in frame.rows.iter().enumerate() {
        for (x, ch) in line.chars().enumerate() {
            let color = frame
                .colors
                .as_ref()
                .and_then(|rows| rows.get(y))
                .and_then(|row| row.get(x))
                .copied()
                .unwrap_or(params.foreground);
            draw_text_mut(
                &mut image,
                Rgb(color),
                4 + (x as u32 * char_width) as i32,
                4 + (y as u32 * line_height) as i32,
                scale,
                &font,
                &ch.to_string(),
            );
        }
    }
    for layer in layers
        .iter()
        .filter(|layer| layer.enabled && !layer.text.is_empty())
    {
        let layer_scale = PxScale::from((height as f32 * layer.size).clamp(8.0, 4096.0));
        let line_height = layer_scale.y.ceil() as i32 + 2;
        let mut y = (height as f32 * layer.y) as i32;
        for text in layer.text.lines() {
            let x = (width as f32 * layer.x) as i32;
            if layer.outline {
                for (dx, dy) in [(-1, 0), (1, 0), (0, -1), (0, 1)] {
                    draw_text_mut(
                        &mut image,
                        Rgb([0, 0, 0]),
                        x + dx,
                        y + dy,
                        layer_scale,
                        &font,
                        text,
                    );
                }
            }
            draw_text_mut(&mut image, Rgb(layer.color), x, y, layer_scale, &font, text);
            y += line_height;
        }
    }
    Ok(image)
}

pub fn render_at_size(
    frame: &AsciiFrame,
    params: &Params,
    layers: &[TextLayer],
    pixel_size: u32,
    size: Option<(u32, u32)>,
) -> Result<RgbImage> {
    let image = render(frame, params, layers, pixel_size)?;
    match size {
        Some((width, height)) => Ok(image::imageops::resize(
            &image,
            width.max(1),
            height.max(1),
            FilterType::Triangle,
        )),
        None => Ok(image),
    }
}

pub fn save_image(path: &Path, image: &RgbImage) -> Result<()> {
    let format = match path
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase()
        .as_str()
    {
        "jpg" | "jpeg" => ImageFormat::Jpeg,
        "bmp" => ImageFormat::Bmp,
        "webp" => ImageFormat::WebP,
        "tif" | "tiff" => ImageFormat::Tiff,
        _ => ImageFormat::Png,
    };
    DynamicImage::ImageRgb8(image.clone())
        .save_with_format(path, format)
        .with_context(|| format!("Не удалось сохранить {}", path.display()))
}

pub fn save_text(path: &Path, frame: &AsciiFrame, params: &Params, html: bool) -> Result<()> {
    let mut text = String::new();
    if html {
        text.push_str(&format!(
            "<!doctype html><meta charset=\"utf-8\"><pre style=\"background:#{:02x}{:02x}{:02x};color:#eee\">",
            params.background[0], params.background[1], params.background[2]
        ));
    }
    for (y, row) in frame.rows.iter().enumerate() {
        if html {
            for (x, ch) in row.chars().enumerate() {
                let color = frame
                    .colors
                    .as_ref()
                    .and_then(|c| c.get(y))
                    .and_then(|r| r.get(x))
                    .copied()
                    .unwrap_or(params.foreground);
                let escaped = match ch {
                    '&' => "&amp;".to_owned(),
                    '<' => "&lt;".to_owned(),
                    '>' => "&gt;".to_owned(),
                    '"' => "&quot;".to_owned(),
                    _ => ch.to_string(),
                };
                text.push_str(&format!(
                    "<span style=\"color:#{:02x}{:02x}{:02x}\">{escaped}</span>",
                    color[0], color[1], color[2]
                ));
            }
            text.push('\n');
        } else {
            text.push_str(row);
            text.push('\n');
        }
    }
    if html {
        text.push_str("</pre>");
    }
    fs::write(path, text).with_context(|| format!("Не удалось сохранить {}", path.display()))
}

pub fn save_ansi(path: &Path, frame: &AsciiFrame, params: &Params) -> Result<()> {
    let mut text = String::new();
    for (y, row) in frame.rows.iter().enumerate() {
        text.push_str(&format!(
            "\x1b[48;2;{};{};{}m",
            params.background[0], params.background[1], params.background[2]
        ));
        let mut previous = None;
        for (x, ch) in row.chars().enumerate() {
            let color = frame
                .colors
                .as_ref()
                .and_then(|colors| colors.get(y))
                .and_then(|colors| colors.get(x))
                .copied()
                .unwrap_or(params.foreground);
            if previous != Some(color) {
                text.push_str(&format!(
                    "\x1b[38;2;{};{};{}m",
                    color[0], color[1], color[2]
                ));
                previous = Some(color);
            }
            text.push(ch);
        }
        text.push_str("\x1b[0m\n");
    }
    fs::write(path, text).with_context(|| format!("Не удалось сохранить {}", path.display()))
}

pub fn ffmpeg() -> Result<PathBuf> {
    if let Ok(path) = std::env::var("FFMPEG_PATH") {
        if Path::new(&path).is_file() {
            return Ok(path.into());
        }
    }
    for path in ["/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg", "ffmpeg"] {
        if Command::new(path)
            .arg("-version")
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
        {
            return Ok(path.into());
        }
    }
    Err(anyhow!(
        "Не найден ffmpeg. Установите ffmpeg или укажите FFMPEG_PATH."
    ))
}

fn ffprobe() -> Result<PathBuf> {
    let configured = std::env::var("FFMPEG_PATH").ok().and_then(|path| {
        PathBuf::from(path)
            .parent()
            .map(|parent| parent.join("ffprobe"))
    });
    for path in configured.into_iter().chain([
        PathBuf::from("/usr/bin/ffprobe"),
        PathBuf::from("/usr/local/bin/ffprobe"),
        PathBuf::from("ffprobe"),
    ]) {
        if path.is_file()
            || Command::new(&path)
                .arg("-version")
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status()
                .map(|status| status.success())
                .unwrap_or(false)
        {
            return Ok(path);
        }
    }
    Err(anyhow!(
        "Не найден ffprobe. Установите ffprobe вместе с ffmpeg."
    ))
}

fn video_metadata(path: &Path) -> Result<((u32, u32), f32)> {
    let output = Command::new(ffprobe()?)
        .args([
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,avg_frame_rate,r_frame_rate",
            "-of",
            "default=noprint_wrappers=1",
        ])
        .arg(path)
        .output()
        .context("Не удалось запустить ffprobe")?;
    if !output.status.success() {
        return Err(anyhow!(
            "ffprobe не смог прочитать параметры видео: {}",
            String::from_utf8_lossy(&output.stderr).trim()
        ));
    }
    parse_video_metadata(&String::from_utf8_lossy(&output.stdout))
}

fn parse_video_metadata(output: &str) -> Result<((u32, u32), f32)> {
    let values = output
        .lines()
        .filter_map(|line| line.split_once('='))
        .collect::<std::collections::HashMap<_, _>>();
    let width = values
        .get("width")
        .ok_or_else(|| anyhow!("В видео не найден размер кадра"))?
        .parse::<u32>()
        .context("Некорректная ширина видео")?;
    let height = values
        .get("height")
        .ok_or_else(|| anyhow!("В видео не найден размер кадра"))?
        .parse::<u32>()
        .context("Некорректная высота видео")?;
    let fps = values
        .get("avg_frame_rate")
        .and_then(|rate| parse_frame_rate(rate))
        .or_else(|| {
            values
                .get("r_frame_rate")
                .and_then(|rate| parse_frame_rate(rate))
        })
        .ok_or_else(|| anyhow!("В видео не найдена корректная частота кадров"))?;
    if width == 0 || height == 0 {
        return Err(anyhow!("Видео содержит некорректные параметры кадра"));
    }
    Ok(((width, height), fps))
}

fn parse_frame_rate(rate: &str) -> Option<f32> {
    let (numerator, denominator) = rate.split_once('/')?;
    let numerator = numerator.parse::<f32>().ok()?;
    let denominator = denominator.parse::<f32>().ok()?;
    let fps = numerator / denominator;
    (fps.is_finite() && fps > 0.0).then_some(fps)
}

pub fn decode_video(path: &Path, max_frames: usize, params: &Params) -> Result<DecodedVideo> {
    let ff = ffmpeg()?;
    let (size, fps) = video_metadata(path)?;
    let directory = tempfile::tempdir()?;
    let pattern = directory.path().join("frame_%05d.png");
    let status = Command::new(ff)
        .args(["-y", "-v", "error", "-i"])
        .arg(path)
        .args(["-vsync", "0", "-frames:v"])
        .arg(max_frames.to_string())
        .arg(&pattern)
        .status()
        .context("Не удалось запустить ffmpeg")?;
    if !status.success() {
        return Err(anyhow!("ffmpeg не смог декодировать видео"));
    }
    let mut files = fs::read_dir(directory.path())?
        .filter_map(std::result::Result::ok)
        .map(|entry| entry.path())
        .filter(|path| path.extension().is_some_and(|ext| ext == "png"))
        .collect::<Vec<_>>();
    files.sort();
    let frames = files
        .into_iter()
        .map(|path| {
            let image =
                image::open(&path).with_context(|| format!("Ошибка кадра {}", path.display()))?;
            Ok(convert(&image, params))
        })
        .collect::<Result<Vec<_>>>()?;
    Ok(DecodedVideo { frames, size, fps })
}

pub fn export_video(
    path: &Path,
    frames: &[AsciiFrame],
    params: &Params,
    layers: &[TextLayer],
    fps: f32,
    size: u32,
    crf: u32,
    output_size: Option<(u32, u32)>,
) -> Result<()> {
    let ff = ffmpeg()?;
    let first = render_at_size(
        frames
            .first()
            .ok_or_else(|| anyhow!("Нет кадров для экспорта"))?,
        params,
        layers,
        size,
        output_size,
    )?;
    let (width, height) = (first.width(), first.height());
    let ext = path
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("mp4")
        .to_ascii_lowercase();
    let mut command = Command::new(ff);
    command
        .args([
            "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
        ])
        .arg(format!("{width}x{height}"))
        .args(["-framerate", &fps.max(0.01).to_string(), "-i", "-", "-an"]);
    if ext == "gif" {
        command.args(["-vf", "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"]);
    } else if ext == "avi" {
        command.args(["-c:v", "mpeg4", "-q:v", "5"]);
    } else if ext == "webm" {
        command.args(["-c:v", "libvpx-vp9", "-pix_fmt"]);
        command.arg(if width % 2 == 0 && height % 2 == 0 {
            "yuv420p"
        } else {
            "yuv444p"
        });
    } else {
        command.args([
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            &crf.to_string(),
            "-pix_fmt",
            if width % 2 == 0 && height % 2 == 0 {
                "yuv420p"
            } else {
                "yuv444p"
            },
        ]);
    }
    let mut child = command
        .arg(path)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .context("Не удалось запустить ffmpeg для экспорта")?;
    let mut stdin = child
        .stdin
        .take()
        .context("Не удалось открыть поток кадров")?;
    let write_result = (|| -> Result<()> {
        for frame in frames {
            let image = render_at_size(frame, params, layers, size, output_size)?;
            stdin.write_all(image.as_raw())?;
        }
        Ok(())
    })();
    drop(stdin);
    let result = child.wait_with_output()?;
    if !result.status.success() {
        return Err(anyhow!(
            "Ошибка ffmpeg: {}",
            String::from_utf8_lossy(&result.stderr)
        ));
    }
    write_result?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn conversion_produces_expected_grid_and_colors() {
        let image = DynamicImage::ImageRgb8(RgbImage::from_pixel(16, 8, Rgb([255, 255, 255])));
        let params = Params {
            cols: 8,
            ..Params::default()
        };
        let frame = convert(&image, &params);
        assert_eq!(frame.rows.len(), 7);
        assert!(frame.rows.iter().all(|row| row.len() == 8));
        assert_eq!(frame.colors.as_ref().unwrap().len(), 7);
    }

    #[test]
    fn conversion_honors_monochrome_and_inversion() {
        let image = DynamicImage::ImageRgb8(RgbImage::from_pixel(16, 8, Rgb([0, 0, 0])));
        let params = Params {
            cols: 8,
            color: false,
            ..Params::default()
        };
        let normal = convert(&image, &params);
        let inverted = convert(
            &image,
            &Params {
                invert: true,
                ..params
            },
        );
        assert!(normal.colors.is_none());
        assert_eq!(normal.rows[0].as_bytes()[0], b'$');
        assert_eq!(inverted.rows[0].as_bytes()[0], b' ');
    }

    #[test]
    fn rendered_raster_has_nonzero_dimensions() {
        let frame = AsciiFrame {
            rows: vec!["ASCII".into()],
            colors: None,
        };
        let image = render(&frame, &Params::default(), &[], 12).unwrap();
        assert!(image.width() > 0);
        assert!(image.height() > 0);
    }

    #[test]
    fn render_at_size_preserves_requested_dimensions() {
        let frame = AsciiFrame {
            rows: vec!["ASCII".into()],
            colors: None,
        };
        let image = render_at_size(&frame, &Params::default(), &[], 12, Some((321, 123))).unwrap();
        assert_eq!((image.width(), image.height()), (321, 123));
    }

    #[test]
    fn video_metadata_keeps_fractional_frame_rate() {
        let (size, fps) =
            parse_video_metadata("width=1920\nheight=1080\navg_frame_rate=30000/1001\n").unwrap();
        assert_eq!(size, (1920, 1080));
        assert!((fps - 29.97).abs() < 0.01);
    }

    #[test]
    fn video_metadata_falls_back_to_nominal_frame_rate() {
        let (_, fps) =
            parse_video_metadata("width=640\nheight=480\navg_frame_rate=0/0\nr_frame_rate=24/1\n")
                .unwrap();
        assert_eq!(fps, 24.0);
    }

    #[test]
    fn conversion_and_rendering_support_widths_above_previous_limits() {
        let source = DynamicImage::ImageRgb8(RgbImage::from_pixel(1, 1, Rgb([128, 128, 128])));
        let frame = convert(
            &source,
            &Params {
                cols: 1200,
                ..Params::default()
            },
        );
        assert_eq!(frame.rows[0].len(), 1200);

        let wide = AsciiFrame {
            rows: vec!["x".repeat(3500)],
            colors: None,
        };
        let image = render(&wide, &Params::default(), &[], 14).unwrap();
        assert!(image.width() > 20_000);
    }

    #[test]
    fn text_exports_escape_html_and_write_ansi_codes() {
        let directory = tempfile::tempdir().unwrap();
        let frame = AsciiFrame {
            rows: vec!["<&>".into()],
            colors: None,
        };
        let params = Params::default();
        let html_path = directory.path().join("frame.html");
        save_text(&html_path, &frame, &params, true).unwrap();
        let html = fs::read_to_string(html_path).unwrap();
        assert!(html.contains("&lt;"));
        assert!(html.contains("&amp;"));
        assert!(html.contains("&gt;"));

        let ansi_path = directory.path().join("frame.ans");
        save_ansi(&ansi_path, &frame, &params).unwrap();
        let ansi = fs::read_to_string(ansi_path).unwrap();
        assert!(ansi.starts_with("\x1b[48;2;0;0;0m"));
        assert!(ansi.contains("\x1b[0m"));
    }
}
