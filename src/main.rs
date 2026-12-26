mod app;
mod core;

fn main() -> eframe::Result<()> {
    let arguments = std::env::args_os().skip(1).collect::<Vec<_>>();
    if arguments
        .first()
        .is_some_and(|arg| arg == "--help" || arg == "-h")
    {
        println!("ASCII Studio\n\nGUI: ascii-studio [image-or-video]\nCLI: ascii-studio <input-image> <output-file> [--cols N] [--charset NAME] [--no-color]");
        return Ok(());
    }
    if arguments
        .first()
        .is_some_and(|arg| arg == "--version" || arg == "-V")
    {
        println!("ASCII Studio {}", env!("CARGO_PKG_VERSION"));
        return Ok(());
    }
    if arguments.len() > 1 {
        if let Err(error) = run_cli() {
            eprintln!("Ошибка: {error:#}");
            std::process::exit(1);
        }
        return Ok(());
    }
    let startup_file = arguments.first().map(std::path::PathBuf::from);
    let options = eframe::NativeOptions {
        viewport: eframe::egui::ViewportBuilder::default()
            .with_inner_size([1280.0, 820.0])
            .with_min_inner_size([800.0, 560.0]),
        ..Default::default()
    };
    eframe::run_native(
        "ASCII Studio",
        options,
        Box::new(move |cc| {
            let mut app = app::AsciiStudio::new(cc);
            if let Some(path) = startup_file {
                app.open_path(path);
            }
            Ok(Box::new(app))
        }),
    )
}

fn run_cli() -> anyhow::Result<()> {
    use crate::core;
    use std::path::PathBuf;

    let args = std::env::args_os().skip(1).collect::<Vec<_>>();
    if args.len() < 2 {
        anyhow::bail!("Использование: ascii-studio <входное-изображение> <выходной-файл> [--cols N] [--charset NAME] [--no-color]");
    }
    let input = PathBuf::from(&args[0]);
    let output = PathBuf::from(&args[1]);
    let mut params = core::Params::default();
    let mut index = 2;
    while index < args.len() {
        match args[index].to_string_lossy().as_ref() {
            "--cols" if index + 1 < args.len() => {
                params.cols = args[index + 1].to_string_lossy().parse()?;
                index += 2;
            }
            "--charset" if index + 1 < args.len() => {
                let name = args[index + 1].to_string_lossy();
                params.charset = core::CHARSETS
                    .iter()
                    .position(|(candidate, _)| *candidate == name)
                    .ok_or_else(|| anyhow::anyhow!("Неизвестный набор символов: {name}"))?;
                index += 2;
            }
            "--no-color" => {
                params.color = false;
                index += 1;
            }
            other => anyhow::bail!("Неизвестный аргумент: {other}"),
        }
    }
    let image = image::open(&input)?;
    let frame = core::convert(&image, &params);
    match output
        .extension()
        .and_then(|extension| extension.to_str())
        .unwrap_or("")
        .to_ascii_lowercase()
        .as_str()
    {
        "txt" => core::save_text(&output, &frame, &params, false)?,
        "ans" => core::save_ansi(&output, &frame, &params)?,
        "html" => core::save_text(&output, &frame, &params, true)?,
        _ => {
            let raster = core::render(&frame, &params, &[], 12)?;
            core::save_image(&output, &raster)?;
        }
    }
    println!("Сохранено: {}", output.display());
    Ok(())
}
