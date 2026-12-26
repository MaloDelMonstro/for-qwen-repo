use crate::core::{self, AsciiFrame, Params, TextLayer, CHARSETS};
use anyhow::{Context, Result};
use eframe::egui::{self, Color32, RichText, TextureHandle, TextureOptions};
use std::{
    path::{Path, PathBuf},
    sync::mpsc::{self, Receiver},
    thread,
    time::{Duration, Instant},
};

enum TaskResult {
    VideoLoaded(PathBuf, core::DecodedVideo),
    Exported(String),
    Failed(String),
}

pub struct AsciiStudio {
    params: Params,
    layers: Vec<TextLayer>,
    selected_layer: usize,
    source: Option<PathBuf>,
    source_size: Option<(u32, u32)>,
    is_video: bool,
    frames: Vec<AsciiFrame>,
    current_frame: usize,
    texture: Option<TextureHandle>,
    dirty: bool,
    zoom: f64,
    playing: bool,
    last_tick: Instant,
    fps: f32,
    active_tab: usize,
    status: String,
    task: Option<Receiver<TaskResult>>,
    export_format: usize,
    export_crf: u32,
    max_frames: usize,
    pending_recalc: Option<Instant>,
}

impl AsciiStudio {
    pub fn new(cc: &eframe::CreationContext<'_>) -> Self {
        let mut style = (*cc.egui_ctx.style()).clone();
        style.spacing.item_spacing = egui::vec2(8.0, 8.0);
        style.spacing.button_padding = egui::vec2(10.0, 5.0);
        style.spacing.indent = 14.0;
        style.visuals.dark_mode = true;
        style.visuals.panel_fill = Color32::from_rgb(18, 21, 30);
        style.visuals.window_fill = Color32::from_rgb(24, 28, 40);
        style.visuals.extreme_bg_color = Color32::from_rgb(12, 14, 21);
        style.visuals.faint_bg_color = Color32::from_rgb(29, 34, 48);
        style.visuals.selection.bg_fill = Color32::from_rgb(49, 112, 180);
        style.visuals.selection.stroke =
            egui::Stroke::new(1.0_f32, Color32::from_rgb(91, 166, 238));
        style.visuals.widgets.noninteractive.weak_bg_fill = Color32::from_rgb(24, 28, 40);
        style.visuals.widgets.noninteractive.bg_fill = Color32::from_rgb(24, 28, 40);
        style.visuals.widgets.inactive.weak_bg_fill = Color32::from_rgb(38, 44, 61);
        style.visuals.widgets.inactive.bg_fill = Color32::from_rgb(38, 44, 61);
        style.visuals.widgets.hovered.weak_bg_fill = Color32::from_rgb(49, 58, 78);
        style.visuals.widgets.hovered.bg_fill = Color32::from_rgb(49, 58, 78);
        style.visuals.widgets.active.weak_bg_fill = Color32::from_rgb(58, 70, 94);
        style.visuals.widgets.active.bg_fill = Color32::from_rgb(58, 70, 94);
        cc.egui_ctx.set_style(style);
        Self {
            params: Params::default(),
            layers: Vec::new(),
            selected_layer: 0,
            source: None,
            source_size: None,
            is_video: false,
            frames: Vec::new(),
            current_frame: 0,
            texture: None,
            dirty: true,
            zoom: 1.0,
            playing: false,
            last_tick: Instant::now(),
            fps: 15.0,
            active_tab: 0,
            status: "Откройте изображение или видео".into(),
            task: None,
            export_format: 0,
            export_crf: 23,
            max_frames: 2000,
            pending_recalc: None,
        }
    }

    fn selected_frame(&self) -> Option<&AsciiFrame> {
        self.frames
            .get(self.current_frame.min(self.frames.len().saturating_sub(1)))
    }

    fn load_image(&mut self, path: PathBuf) -> Result<()> {
        let image =
            image::open(&path).with_context(|| format!("Не удалось открыть {}", path.display()))?;
        self.source_size = Some((image.width(), image.height()));
        self.frames = vec![core::convert(&image, &self.params)];
        self.source = Some(path);
        self.is_video = false;
        self.current_frame = 0;
        self.layers.clear();
        self.dirty = true;
        self.status = "Изображение загружено".into();
        Ok(())
    }

    fn load_video(&mut self, path: PathBuf) {
        if self.task.is_some() {
            self.status = "Дождитесь завершения текущей операции".into();
            return;
        }
        if self.source.as_ref() != Some(&path) {
            self.layers.clear();
            self.frames.clear();
            self.current_frame = 0;
            self.texture = None;
            self.dirty = true;
        }
        self.source = Some(path.clone());
        let params = self.params.clone();
        let path_for_thread = path.clone();
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let result = core::decode_video(&path_for_thread, 900, &params);
            let message = match result {
                Ok(frames) => TaskResult::VideoLoaded(path_for_thread, frames),
                Err(error) => TaskResult::Failed(error.to_string()),
            };
            let _ = tx.send(message);
        });
        self.task = Some(rx);
        self.is_video = true;
        self.playing = false;
        self.status = "Декодирование видео…".into();
    }

    fn recalculate(&mut self) {
        let Some(path) = self.source.clone() else {
            return;
        };
        if self.is_video {
            self.load_video(path);
        } else {
            match image::open(&path) {
                Ok(image) => {
                    self.frames = vec![core::convert(&image, &self.params)];
                    self.status = "Изображение пересчитано".into();
                }
                Err(error) => self.status = error.to_string(),
            }
        }
        self.dirty = true;
    }

    pub fn open_path(&mut self, path: PathBuf) {
        if self.task.is_some() {
            self.status = "Дождитесь завершения текущей операции".into();
            return;
        }
        if is_video_path(&path) {
            self.load_video(path);
        } else if let Err(error) = self.load_image(path) {
            self.status = error.to_string();
        }
    }

    fn refresh_texture(&mut self, ctx: &egui::Context) {
        if !self.dirty {
            return;
        }
        self.dirty = false;
        if let Some(frame) = self.selected_frame() {
            match core::render_at_size(frame, &self.params, &self.layers, 14, self.source_size) {
                Ok(image) => {
                    let size = [image.width() as usize, image.height() as usize];
                    let pixels = image.as_raw();
                    let color_image = egui::ColorImage::from_rgb(size, pixels);
                    self.texture =
                        Some(ctx.load_texture("preview", color_image, TextureOptions::LINEAR));
                }
                Err(error) => self.status = error.to_string(),
            }
        }
    }

    fn open_file(&mut self) {
        let Some(path) = rfd::FileDialog::new()
            .add_filter(
                "Изображения и видео",
                &[
                    "png", "jpg", "jpeg", "bmp", "gif", "webp", "tif", "tiff", "mp4", "mkv", "avi",
                    "mov", "webm", "m4v", "flv", "wmv", "mpg", "mpeg", "ogv", "3gp",
                ],
            )
            .pick_file()
        else {
            return;
        };
        self.open_path(path);
    }

    fn save_current(&mut self) {
        if self.frames.is_empty() {
            self.status = "Сначала откройте изображение или видео".into();
            return;
        }
        let extensions = ["png", "jpg", "bmp", "webp", "tiff", "txt", "ans", "html"];
        let extension = extensions[self.export_format];
        let mut dialog = rfd::FileDialog::new().add_filter(extension.to_uppercase(), &[extension]);
        if let Some(source) = &self.source {
            if let Some(name) = source.file_stem().and_then(|s| s.to_str()) {
                dialog = dialog.set_file_name(format!("{name}_ascii.{extension}"));
            }
        }
        let Some(path) = dialog.save_file() else {
            return;
        };
        let Some(frame) = self.selected_frame().cloned() else {
            return;
        };
        let params = self.params.clone();
        let layers = self.layers.clone();
        let result = if extension == "ans" {
            core::save_ansi(&path, &frame, &params)
        } else if matches!(extension, "txt" | "html") {
            core::save_text(&path, &frame, &params, extension == "html")
        } else {
            core::render_at_size(&frame, &params, &layers, 24, self.source_size)
                .and_then(|image| core::save_image(&path, &image))
        };
        self.status = result
            .map(|_| format!("Сохранено: {}", path.display()))
            .unwrap_or_else(|error| error.to_string());
    }

    fn export_video(&mut self) {
        if self.frames.is_empty() {
            self.status = "Сначала откройте изображение или видео".into();
            return;
        }
        if self.task.is_some() {
            self.status = "Дождитесь завершения текущей операции".into();
            return;
        }
        let Some(path) = rfd::FileDialog::new()
            .add_filter("Видео", &["mp4", "mkv", "webm", "avi", "gif"])
            .save_file()
        else {
            return;
        };
        let frames = if self.is_video {
            self.frames.iter().take(self.max_frames).cloned().collect()
        } else {
            vec![self.frames[0].clone(); (self.fps as usize * 3).max(1)]
        };
        let params = self.params.clone();
        let layers = self.layers.clone();
        let fps = self.fps;
        let source_size = self.source_size;
        let crf = self.export_crf;
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let result =
                core::export_video(&path, &frames, &params, &layers, fps, 14, crf, source_size);
            let message = result
                .map(|_| TaskResult::Exported(format!("Сохранено: {}", path.display())))
                .unwrap_or_else(|error| TaskResult::Failed(error.to_string()));
            let _ = tx.send(message);
        });
        self.task = Some(rx);
        self.status = "Экспорт видео…".into();
    }

    fn handle_task(&mut self, ctx: &egui::Context) {
        let result = self.task.as_ref().and_then(|rx| rx.try_recv().ok());
        if let Some(result) = result {
            self.task = None;
            match result {
                TaskResult::VideoLoaded(path, video) => {
                    if video.frames.is_empty() {
                        self.status = "В видео не найдено кадров".into();
                    } else {
                        self.source = Some(path);
                        self.source_size = Some(video.size);
                        self.fps = video.fps;
                        self.frames = video.frames;
                        self.current_frame = 0;
                        self.dirty = true;
                        self.status = format!("Видео загружено: {} кадров", self.frames.len());
                    }
                }
                TaskResult::Exported(message) => self.status = message,
                TaskResult::Failed(message) => self.status = format!("Ошибка: {message}"),
            }
        }
        if self.task.is_some() {
            ctx.request_repaint_after(Duration::from_millis(80));
        }
    }

    fn preview(&mut self, ui: &mut egui::Ui, ctx: &egui::Context) {
        ui.horizontal(|ui| {
            ui.add(
                egui::Label::new(RichText::new("Предпросмотр").size(16.0).strong())
                    .selectable(false),
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if ui
                    .button(RichText::new("100%").color(Color32::from_rgb(190, 205, 225)))
                    .on_hover_text("Сбросить масштаб")
                    .clicked()
                {
                    self.zoom = 1.0;
                }
                if ui.button("＋").clicked() {
                    self.zoom *= 1.25;
                }
                if ui.button("－").clicked() {
                    self.zoom = (self.zoom / 1.25).max(0.01);
                }
                ui.label(
                    RichText::new(format!("{:.0}%", self.zoom * 100.0))
                        .monospace()
                        .color(Color32::from_rgb(155, 170, 195)),
                );
            });
        });
        ui.add_space(2.0);
        let canvas_height = (ui.available_height() - 42.0).max(120.0);
        let viewport = ui.available_rect_before_wrap();
        let pointer = ui.input(|input| input.pointer.hover_pos());
        let over_canvas = pointer.is_some_and(|pos| {
            pos.x >= viewport.min.x
                && pos.x <= viewport.max.x
                && pos.y >= viewport.min.y
                && pos.y <= viewport.min.y + canvas_height
        });
        if over_canvas {
            let wheel = ui.input_mut(|input| {
                let delta = input.raw_scroll_delta.y;
                input.raw_scroll_delta = egui::Vec2::ZERO;
                input.smooth_scroll_delta = egui::Vec2::ZERO;
                delta
            });
            if wheel != 0.0 {
                self.zoom = (self.zoom * (wheel as f64 * 0.004_f64).exp()).max(0.01_f64);
            }
        }
        self.refresh_texture(ctx);
        egui::Frame::new()
            .fill(Color32::from_rgb(16, 16, 20))
            .stroke(egui::Stroke::new(1.0_f32, Color32::from_rgb(44, 49, 58)))
            .inner_margin(5.0)
            .show(ui, |ui| {
                egui::ScrollArea::both()
                    .max_height(canvas_height)
                    .auto_shrink([false, false])
                    .show(ui, |ui| {
                        if let Some(texture) = &self.texture {
                            let native = texture.size_vec2();
                            let size = native * (self.zoom as f32);
                            ui.add(
                                egui::Image::new((texture.id(), size)).sense(egui::Sense::hover()),
                            );
                        } else {
                            ui.centered_and_justified(|ui| {
                                ui.label("Откройте изображение или видео\nФайл → Открыть");
                            });
                        }
                    });
            });
        ui.horizontal(|ui| {
            if ui
                .button(if self.playing {
                    "⏸ Пауза"
                } else {
                    "▶ Играть"
                })
                .clicked()
            {
                self.playing = !self.playing;
                self.last_tick = Instant::now();
            }
            if ui.button("⏮").clicked() {
                self.current_frame = self.current_frame.saturating_sub(1);
                self.dirty = true;
            }
            if ui.button("⏭").clicked() {
                self.current_frame =
                    (self.current_frame + 1).min(self.frames.len().saturating_sub(1));
                self.dirty = true;
            }
            if !self.frames.is_empty() {
                let mut frame = self.current_frame;
                if ui
                    .add(egui::Slider::new(&mut frame, 0..=self.frames.len() - 1).show_value(false))
                    .changed()
                {
                    self.current_frame = frame;
                    self.dirty = true;
                }
                ui.label(format!(
                    "{} / {}",
                    self.current_frame + 1,
                    self.frames.len()
                ));
            } else {
                ui.label("0 / 0");
            }
        });
    }

    fn conversion_tab(&mut self, ui: &mut egui::Ui) {
        ui.heading("Источник");
        ui.horizontal(|ui| {
            if ui.button("Открыть файл…").clicked() {
                self.open_file();
            }
            if ui.button("Пустой холст").clicked() {
                self.source = None;
                self.source_size = None;
                self.is_video = false;
                self.frames = vec![AsciiFrame {
                    rows: Vec::new(),
                    colors: None,
                }];
                self.layers = vec![TextLayer {
                    text: "Ваш текст".into(),
                    x: 0.5,
                    y: 0.5,
                    size: 0.08,
                    color: [255, 255, 0],
                    enabled: true,
                    outline: true,
                }];
                self.dirty = true;
            }
        });
        ui.label(
            self.source
                .as_ref()
                .map(|path| path.display().to_string())
                .unwrap_or_else(|| "Источник не выбран".into()),
        );
        ui.separator();
        ui.heading("Параметры ASCII");
        let old_params = self.params.clone();
        egui::ComboBox::from_label("Набор символов")
            .selected_text(CHARSETS[self.params.charset].0)
            .show_ui(ui, |ui| {
                for (index, (name, _)) in CHARSETS.iter().enumerate() {
                    ui.selectable_value(&mut self.params.charset, index, *name);
                }
            });
        ui.horizontal(|ui| {
            ui.label("Ширина (символов):");
            ui.add(
                egui::DragValue::new(&mut self.params.cols)
                    .range(20..=u32::MAX)
                    .speed(1),
            );
        });
        ui.add(egui::Slider::new(&mut self.params.aspect, 0.2..=1.5).text("Пропорция строк"));
        ui.add(egui::Slider::new(&mut self.params.brightness, 0.2..=2.5).text("Яркость"));
        ui.add(egui::Slider::new(&mut self.params.contrast, 0.2..=2.5).text("Контраст"));
        ui.checkbox(&mut self.params.color, "Цветной ASCII");
        ui.checkbox(&mut self.params.invert, "Инвертировать яркость");
        ui.checkbox(&mut self.params.edges, "Режим контуров");
        ui.horizontal(|ui| {
            ui.label("Фон");
            if ui
                .color_edit_button_srgb(&mut self.params.background)
                .changed()
            {
                self.dirty = true;
            }
            ui.label("Текст");
            if ui
                .color_edit_button_srgb(&mut self.params.foreground)
                .changed()
            {
                self.dirty = true;
            }
        });
        if self.params != old_params {
            self.dirty = true;
            if self.is_video {
                self.pending_recalc = Some(Instant::now());
            } else if let Some(path) = self.source.clone() {
                if let Ok(image) = image::open(path) {
                    self.frames = vec![core::convert(&image, &self.params)];
                }
            }
        }
        if ui.button("Пересчитать").clicked() {
            self.recalculate();
        }
        ui.add_space(8.0);
        ui.label("Для увеличения используйте колесо мыши над предпросмотром; верхнего предела масштаба нет.");
    }

    fn text_tab(&mut self, ui: &mut egui::Ui) {
        ui.heading("Слои текста");
        ui.horizontal(|ui| {
            if ui.button("＋ Добавить слой").clicked() {
                self.layers.push(TextLayer {
                    text: "Ваш текст".into(),
                    x: 0.5,
                    y: 0.5,
                    size: 0.08,
                    color: [255, 255, 0],
                    enabled: true,
                    outline: true,
                });
                self.selected_layer = self.layers.len() - 1;
                self.dirty = true;
            }
            if ui.button("－ Удалить").clicked() && !self.layers.is_empty() {
                self.layers
                    .remove(self.selected_layer.min(self.layers.len() - 1));
                self.selected_layer = self.selected_layer.min(self.layers.len().saturating_sub(1));
                self.dirty = true;
            }
        });
        if self.layers.is_empty() {
            ui.label("Добавьте слой, чтобы разместить текст поверх ASCII.");
            return;
        }
        egui::ComboBox::from_label("Слой")
            .selected_text(format!("Слой {}", self.selected_layer + 1))
            .show_ui(ui, |ui| {
                for index in 0..self.layers.len() {
                    ui.selectable_value(
                        &mut self.selected_layer,
                        index,
                        format!("Слой {}", index + 1),
                    );
                }
            });
        let layer = &mut self.layers[self.selected_layer];
        let mut changed = ui.checkbox(&mut layer.enabled, "Показывать").changed();
        ui.label("Текст");
        changed |= ui
            .add(egui::TextEdit::multiline(&mut layer.text).desired_rows(4))
            .changed();
        changed |= ui
            .add(egui::Slider::new(&mut layer.x, 0.0..=1.0).text("Позиция X"))
            .changed();
        changed |= ui
            .add(egui::Slider::new(&mut layer.y, 0.0..=1.0).text("Позиция Y"))
            .changed();
        changed |= ui
            .add(egui::Slider::new(&mut layer.size, 0.02..=0.4).text("Размер"))
            .changed();
        changed |= ui.checkbox(&mut layer.outline, "Обводка").changed();
        ui.horizontal(|ui| {
            ui.label("Цвет текста");
            changed |= ui.color_edit_button_srgb(&mut layer.color).changed();
        });
        self.dirty |= changed;
    }

    fn export_tab(&mut self, ui: &mut egui::Ui) {
        ui.heading("Сохранение текущего кадра");
        egui::ComboBox::from_label("Формат изображения / текста")
            .selected_text(
                ["PNG", "JPEG", "BMP", "WEBP", "TIFF", "TXT", "ANSI", "HTML"][self.export_format],
            )
            .show_ui(ui, |ui| {
                for (index, name) in ["PNG", "JPEG", "BMP", "WEBP", "TIFF", "TXT", "ANSI", "HTML"]
                    .iter()
                    .enumerate()
                {
                    ui.selectable_value(&mut self.export_format, index, *name);
                }
            });
        if ui.button("Сохранить кадр…").clicked() {
            self.save_current();
        }
        ui.separator();
        ui.heading("Экспорт видео / анимации");
        ui.add(egui::Slider::new(&mut self.fps, 1.0..=240.0).text("Кадров в секунду"));
        ui.add(egui::Slider::new(&mut self.export_crf, 14..=34).text("Качество видео (CRF)"));
        ui.add(egui::Slider::new(&mut self.max_frames, 1..=2000).text("Макс. кадров"));
        if ui.button("Сохранить видео / GIF…").clicked() {
            self.export_video();
        }
        ui.label("Формат выбирается по расширению: MP4, MKV, WebM, AVI или GIF. Статичное изображение повторяется 3 секунды.");
    }
}

impl eframe::App for AsciiStudio {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        self.handle_task(ctx);
        if self
            .pending_recalc
            .is_some_and(|at| at.elapsed() >= Duration::from_millis(350))
            && self.task.is_none()
        {
            self.pending_recalc = None;
            if let Some(path) = self.source.clone() {
                self.load_video(path);
            }
        }
        if self.playing && !self.frames.is_empty() {
            if self.last_tick.elapsed() >= Duration::from_secs_f32(1.0 / self.fps.max(1.0)) {
                self.current_frame = (self.current_frame + 1) % self.frames.len();
                self.dirty = true;
                self.last_tick = Instant::now();
            }
            ctx.request_repaint_after(Duration::from_millis(12));
        }
        egui::TopBottomPanel::top("menu").show(ctx, |ui| {
            egui::Frame::new()
                .fill(Color32::from_rgb(24, 28, 40))
                .inner_margin(egui::Margin::symmetric(8, 3))
                .show(ui, |ui| {
                    egui::menu::bar(ui, |ui| {
                        ui.menu_button("Файл", |ui| {
                            if ui.button("Открыть…").clicked() {
                                self.open_file();
                                ui.close_menu();
                            }
                            if ui.button("Выход").clicked() {
                                ctx.send_viewport_cmd(egui::ViewportCommand::Close);
                            }
                        });
                        ui.menu_button("Справка", |ui| {
                            ui.label(RichText::new("ASCII Studio 2.0").strong());
                            ui.label("Конвертер изображений и видео в ASCII-арт.");
                            ui.label("Масштабирование колесом мыши без верхнего предела.");
                        });
                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                            ui.label(
                                RichText::new("ASCII Studio")
                                    .size(13.0)
                                    .color(Color32::from_rgb(155, 170, 195)),
                            );
                        });
                    });
                });
        });
        egui::TopBottomPanel::bottom("status").show(ctx, |ui| {
            egui::Frame::new()
                .fill(Color32::from_rgb(24, 28, 40))
                .inner_margin(egui::Margin::symmetric(10, 5))
                .show(ui, |ui| {
                    ui.label(
                        RichText::new(&self.status)
                            .size(12.0)
                            .color(Color32::from_rgb(180, 190, 205)),
                    );
                });
        });
        egui::SidePanel::right("settings")
            .resizable(false)
            .exact_width(390.0)
            .frame(
                egui::Frame::new()
                    .fill(Color32::from_rgb(21, 24, 34))
                    .inner_margin(egui::Margin::symmetric(12, 10))
                    .stroke(egui::Stroke::new(1.0_f32, Color32::from_rgb(38, 44, 58))),
            )
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = 2.0;
                    for (index, label) in ["Конвертация", "Текст", "Сохранение"].iter().enumerate()
                    {
                        if ui
                            .selectable_label(self.active_tab == index, *label)
                            .clicked()
                        {
                            self.active_tab = index;
                        }
                    }
                });
                ui.add_space(4.0);
                egui::ScrollArea::vertical()
                    .auto_shrink([false, false])
                    .show(ui, |ui| match self.active_tab {
                        0 => self.conversion_tab(ui),
                        1 => self.text_tab(ui),
                        _ => self.export_tab(ui),
                    });
            });
        egui::CentralPanel::default().show(ctx, |ui| {
            egui::Frame::new()
                .fill(Color32::from_rgb(18, 21, 30))
                .inner_margin(egui::Margin::same(10))
                .show(ui, |ui| {
                    self.preview(ui, ctx);
                });
        });
        if self.task.is_some() {
            egui::Window::new("Выполняется операция")
                .collapsible(false)
                .resizable(false)
                .show(ctx, |ui| {
                    ui.spinner();
                    ui.label(&self.status);
                });
        }
    }
}

fn is_video_path(path: &Path) -> bool {
    matches!(
        path.extension()
            .and_then(|extension| extension.to_str())
            .unwrap_or("")
            .to_ascii_lowercase()
            .as_str(),
        "mp4"
            | "mkv"
            | "avi"
            | "mov"
            | "webm"
            | "m4v"
            | "flv"
            | "wmv"
            | "mpg"
            | "mpeg"
            | "ogv"
            | "3gp"
            | "gif"
    )
}
