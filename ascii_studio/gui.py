"""GUI приложения ASCII Studio (PyQt6).

Возможности:
  * Открытие картинки или видео, перевод в ASCII-арт.
  * Встроенный редактор: вставка/редактирование своих текстовых слоёв поверх
    ASCII-полотна (позиция, размер, цвет, выравнивание, обводка).
  * Предпросмотр с проигрыванием и покадровой перемоткой для видео.
  * Сохранение результата: PNG, JPEG, BMP, WEBP, TIFF, TXT, ANSI (.txt/.ans),
    HTML, MP4, MKV, WebM, AVI, GIF.
"""

from __future__ import annotations

import os
import tempfile
import threading
import traceback

import numpy as np
from PIL import Image

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QObject
from PyQt6.QtGui import QAction, QColor, QImage, QPixmap, QFont
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton, QVBoxLayout,
    QHBoxLayout, QFormLayout, QGridLayout, QComboBox, QCheckBox, QSlider,
    QLineEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QColorDialog, QFileDialog,
    QMessageBox, QTabWidget, QGroupBox, QListWidget, QSplitter, QProgressBar,
    QStatusBar, QAbstractItemView, QPlainTextEdit,
)

from . import APP_NAME, __version__
from . import core as C


# ---------------------------------------------------------------------------
# Worker-сигналы
# ---------------------------------------------------------------------------

class WorkerSignals(QObject):
    frame_ready = pyqtSignal(int, object)   # index, QImage
    progress = pyqtSignal(int, int)         # done, total
    finished = pyqtSignal(str)              # message / path
    error = pyqtSignal(str)


def pil_to_qimage(img: Image.Image) -> QImage:
    img = img.convert("RGB")
    data = img.tobytes("raw", "RGB")
    qimg = QImage(data, img.width, img.height, img.width * 3,
                  QImage.Format.Format_RGB888)
    return qimg.copy()


# ---------------------------------------------------------------------------
# Предпросмотр
# ---------------------------------------------------------------------------

class Preview(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 240)
        self.setText("Откройте изображение или видео\n(Файл → Открыть)")
        self.setStyleSheet("background:#101014; color:#7f8795;"
                           "border:1px solid #2c313a; font-size:14px;")
        from PyQt6.QtWidgets import QSizePolicy
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def show_pil(self, img: Image.Image):
        pm = QPixmap.fromImage(pil_to_qimage(img))
        self.setPixmap(pm.scaled(self.size(),
                                 Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation))
        self.setText("")


# ---------------------------------------------------------------------------
# Главное окно
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    MAX_PREVIEW_FRAMES = 900

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.resize(1280, 820)

        self.project = C.Project(kind="blank")
        self.current_frame = 0
        self.playing = False
        self._busy = False
        self._font_path = None
        self.pixel_size = 12          # размер символа в превью
        self.frames_cache = {}        # path -> (rows, colors) для картинок
        self.video_frames = []        # [(rows, colors)] для видео
        self._conv_token = 0

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

        self._build_ui()
        self._connect_params()
        self._make_menu()

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.status.showMessage("Готово. Поддерживаются изображения и видео, экспорт в PNG/JPEG/TXT/MP4/GIF и др.")

    # ---------------- UI -------------------------------------------------

    def _build_ui(self):
        splitter = QSplitter()
        self.setCentralWidget(splitter)

        # --- левая колонка: предпросмотр + плеер --------------------------
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(6, 6, 6, 6)

        self.preview = Preview()
        lv.addWidget(self.preview, 1)

        pl = QHBoxLayout()
        self.btn_play = QPushButton("▶ Играть")
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_prev = QPushButton("⏮")
        self.btn_prev.clicked.connect(lambda: self.seek(-1))
        self.btn_next = QPushButton("⏭")
        self.btn_next.clicked.connect(lambda: self.seek(+1))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setEnabled(False)
        self.slider.valueChanged.connect(self._slider_moved)
        self.frame_label = QLabel("0 / 0")
        pl.addWidget(self.btn_play)
        pl.addWidget(self.btn_prev)
        pl.addWidget(self.btn_next)
        pl.addWidget(self.slider, 1)
        pl.addWidget(self.frame_label)
        lv.addLayout(pl)

        rl = QHBoxLayout()
        rl.addWidget(QLabel("Масштаб предпросмотра:"))
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(4, 28)
        self.zoom.setValue(12)
        self.zoom.valueChanged.connect(self._zoom_changed)
        rl.addWidget(self.zoom, 1)
        lv.addLayout(rl)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        lv.addWidget(self.progress)

        # --- правая колонка: вкладки --------------------------------------
        tabs = QTabWidget()
        tabs.addTab(self._build_convert_tab(), "Конвертация")
        tabs.addTab(self._build_text_tab(), "Редактор текста")
        tabs.addTab(self._build_export_tab(), "Сохранение")

        splitter.addWidget(left)
        splitter.addWidget(tabs)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

    def _build_convert_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        g = QGroupBox("Источник")
        gv = QVBoxLayout(g)
        row = QHBoxLayout()
        b1 = QPushButton("🖼 Открыть картинку")
        b1.clicked.connect(self.open_image)
        b2 = QPushButton("🎬 Открыть видео")
        b2.clicked.connect(self.open_video)
        b3 = QPushButton("✚ Пустой холст")
        b3.clicked.connect(self.new_blank)
        row.addWidget(b1); row.addWidget(b2); row.addWidget(b3)
        gv.addLayout(row)
        self.src_label = QLabel("Источник не выбран")
        self.src_label.setWordWrap(True)
        gv.addWidget(self.src_label)
        v.addWidget(g)

        g2 = QGroupBox("Параметры ASCII")
        f = QFormLayout(g2)
        self.cb_charset = QComboBox()
        self.cb_charset.addItems(list(C.CHARSETS.keys()))
        f.addRow("Набор символов:", self.cb_charset)

        self.sp_cols = QSpinBox()
        self.sp_cols.setRange(20, 400)
        self.sp_cols.setValue(self.project.params.cols)
        f.addRow("Ширина (символов):", self.sp_cols)

        self.ds_aspect = QDoubleSpinBox()
        self.ds_aspect.setRange(0.2, 1.5)
        self.ds_aspect.setSingleStep(0.05)
        self.ds_aspect.setValue(self.project.params.aspect)
        f.addRow("Пропорция строк:", self.ds_aspect)

        self.sl_bright = QSlider(Qt.Orientation.Horizontal)
        self.sl_bright.setRange(20, 250)
        self.sl_bright.setValue(100)
        f.addRow("Яркость:", self.sl_bright)

        self.sl_contrast = QSlider(Qt.Orientation.Horizontal)
        self.sl_contrast.setRange(20, 250)
        self.sl_contrast.setValue(100)
        f.addRow("Контраст:", self.sl_contrast)

        self.ck_color = QCheckBox("Цветной ASCII (truecolor)")
        self.ck_color.setChecked(True)
        f.addRow(self.ck_color)

        self.ck_invert = QCheckBox("Инвертировать яркость")
        f.addRow(self.ck_invert)

        self.ck_edges = QCheckBox("Режим контуров (edge)")
        f.addRow(self.ck_edges)
        v.addWidget(g2)

        g3 = QGroupBox("Цвета растра")
        gh = QGridLayout(g3)
        self.bg_btn = QPushButton("Фон")
        self.fg_btn = QPushButton("Текст (без цвета)")
        self._bg = (0, 0, 0)
        self._fg = (240, 240, 240)
        self.bg_btn.clicked.connect(lambda: self._pick_color("bg"))
        self.fg_btn.clicked.connect(lambda: self._pick_color("fg"))
        gh.addWidget(self.bg_btn, 0, 0)
        gh.addWidget(self.fg_btn, 0, 1)
        v.addWidget(g3)
        v.addStretch(1)
        return w

    def _build_text_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        hint = QLabel("Вставьте свой текст поверх ASCII-картинки. "
                      "Слои можно размещать в любой точке кадра.")
        hint.setWordWrap(True)
        v.addWidget(hint)

        self.layer_list = QListWidget()
        self.layer_list.setMaximumHeight(90)
        self.layer_list.currentRowChanged.connect(self._layer_selected)
        v.addWidget(self.layer_list)

        lr = QHBoxLayout()
        b_add = QPushButton("＋ Добавить слой")
        b_add.clicked.connect(self.add_layer)
        b_del = QPushButton("－ Удалить")
        b_del.clicked.connect(self.del_layer)
        self.ck_layer_on = QCheckBox("Показывать")
        self.ck_layer_on.setChecked(True)
        self.ck_layer_on.toggled.connect(self._layer_toggled)
        lr.addWidget(b_add); lr.addWidget(b_del); lr.addStretch(1)
        lr.addWidget(self.ck_layer_on)
        v.addLayout(lr)

        form = QFormLayout()
        self.txt_edit = QPlainTextEdit()
        self.txt_edit.setPlaceholderText("Введите ваш текст…\nПоддерживается несколько строк.")
        self.txt_edit.textChanged.connect(self._text_changed)
        form.addRow("Текст:", self.txt_edit)

        self.sl_x = QSlider(Qt.Orientation.Horizontal); self.sl_x.setRange(0, 100); self.sl_x.setValue(50)
        self.sl_y = QSlider(Qt.Orientation.Horizontal); self.sl_y.setRange(0, 100); self.sl_y.setValue(50)
        self.sl_size = QSlider(Qt.Orientation.Horizontal); self.sl_size.setRange(2, 40); self.sl_size.setValue(8)
        form.addRow("Позиция X (%):", self.sl_x)
        form.addRow("Позиция Y (%):", self.sl_y)
        form.addRow("Размер шрифта (% высоты):", self.sl_size)
        for sl in (self.sl_x, self.sl_y, self.sl_size):
            sl.valueChanged.connect(self._geom_changed)

        ar = QHBoxLayout()
        self.cb_align = QComboBox(); self.cb_align.addItems(["left", "center", "right"])
        self.cb_valign = QComboBox(); self.cb_valign.addItems(["top", "middle", "bottom"])
        self.ck_outline = QCheckBox("Обводка")
        self.ck_outline.setChecked(True)
        self.color_btn = QPushButton("Цвет текста")
        self._ov_color = (255, 255, 0)
        self.color_btn.clicked.connect(self._pick_overlay_color)
        self.sp_anchor = QSpinBox(); self.sp_anchor.setRange(-1, 100000); self.sp_anchor.setValue(-1)
        self.sp_anchor.setToolTip("-1 = на всех кадрах видео, иначе номер кадра")
        ar.addWidget(QLabel("Гориз.:")); ar.addWidget(self.cb_align)
        ar.addWidget(QLabel("Верт.:")); ar.addWidget(self.cb_valign)
        ar.addWidget(self.ck_outline)
        ar.addWidget(self.color_btn)
        form.addRow(ar)
        form.addRow("Кадр-привязка:", self.sp_anchor)
        v.addLayout(form)

        for cb in (self.cb_align, self.cb_valign):
            cb.currentIndexChanged.connect(self._geom_changed)
        self.ck_outline.toggled.connect(self._geom_changed)
        self.sp_anchor.valueChanged.connect(self._geom_changed)

        v.addStretch(1)
        return w

    def _build_export_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        g = QGroupBox("Экспорт текущего кадра")
        gv = QVBoxLayout(g)
        r1 = QHBoxLayout()
        self.exp_png = QPushButton("PNG"); self.exp_png.clicked.connect(lambda: self.export_current("png"))
        self.exp_jpg = QPushButton("JPEG"); self.exp_jpg.clicked.connect(lambda: self.export_current("jpg"))
        self.exp_bmp = QPushButton("BMP"); self.exp_bmp.clicked.connect(lambda: self.export_current("bmp"))
        self.exp_webp = QPushButton("WEBP"); self.exp_webp.clicked.connect(lambda: self.export_current("webp"))
        self.exp_tif = QPushButton("TIFF"); self.exp_tif.clicked.connect(lambda: self.export_current("tif"))
        for b in (self.exp_png, self.exp_jpg, self.exp_bmp, self.exp_webp, self.exp_tif):
            r1.addWidget(b)
        gv.addLayout(r1)
        r2 = QHBoxLayout()
        self.exp_txt = QPushButton("TXT (ascii)")
        self.exp_txt.clicked.connect(lambda: self.export_current("txt"))
        self.exp_ans = QPushButton("TXT (ANSI-цвет)")
        self.exp_ans.clicked.connect(lambda: self.export_current("ans"))
        self.exp_html = QPushButton("HTML")
        self.exp_html.clicked.connect(lambda: self.export_current("html"))
        r2.addWidget(self.exp_txt); r2.addWidget(self.exp_ans); r2.addWidget(self.exp_html)
        r2.addStretch(1)
        gv.addLayout(r2)
        v.addWidget(g)

        g2 = QGroupBox("Экспорт видео / анимации")
        f2 = QFormLayout(g2)
        self.exp_fps = QDoubleSpinBox()
        self.exp_fps.setRange(1, 120); self.exp_fps.setValue(15)
        f2.addRow("FPS результата:", self.exp_fps)
        self.exp_quality = QSlider(Qt.Orientation.Horizontal)
        self.exp_quality.setRange(14, 34)
        self.exp_quality.setValue(23)
        self.exp_quality.setToolTip("CRF: меньше — лучше качество")
        f2.addRow("Качество (CRF, меньше=лучше):", self.exp_quality)
        self.exp_maxframes = QSpinBox()
        self.exp_maxframes.setRange(1, 100000); self.exp_maxframes.setValue(2000)
        f2.addRow("Макс. кадров:", self.exp_maxframes)

        r3 = QHBoxLayout()
        self.exp_mp4 = QPushButton("Сохранить MP4")
        self.exp_mp4.clicked.connect(lambda: self.export_video("mp4"))
        self.exp_mkv = QPushButton("MKV")
        self.exp_mkv.clicked.connect(lambda: self.export_video("mkv"))
        self.exp_webm = QPushButton("WebM")
        self.exp_webm.clicked.connect(lambda: self.export_video("webm"))
        self.exp_avi = QPushButton("AVI")
        self.exp_avi.clicked.connect(lambda: self.export_video("avi"))
        self.exp_gif = QPushButton("GIF")
        self.exp_gif.clicked.connect(lambda: self.export_video("gif"))
        for b in (self.exp_mp4, self.exp_mkv, self.exp_webm, self.exp_avi, self.exp_gif):
            r3.addWidget(b)
        gv2 = r3
        f2.addRow(gv2)
        v.addWidget(g2)

        self.exp_note = QLabel("Для видео-экспорта сначала откройте видеофайл. "
                               "Изображение будет экспортировано как короткое зацикленное видео.")
        self.exp_note.setWordWrap(True)
        v.addWidget(self.exp_note)
        v.addStretch(1)
        return w

    def _make_menu(self):
        m_file = self.menuBar().addMenu("Файл")
        a = QAction("Открыть картинку…", self); a.triggered.connect(self.open_image); m_file.addAction(a)
        a = QAction("Открыть видео…", self); a.triggered.connect(self.open_video); m_file.addAction(a)
        a = QAction("Новый пустой холст", self); a.triggered.connect(self.new_blank); m_file.addAction(a)
        m_file.addSeparator()
        a = QAction("Выход", self); a.setShortcut("Ctrl+Q"); a.triggered.connect(self.close); m_file.addAction(a)

        m_help = self.menuBar().addMenu("Справка")
        a = QAction("О программе", self)
        a.triggered.connect(lambda: QMessageBox.about(
            self, "О программе",
            f"<b>{APP_NAME} {__version__}</b><br>"
            "Конвертер изображений и видео в ASCII-арт.<br>"
            "Редактор текста, экспорт PNG/JPEG/BMP/WEBP/TIFF/TXT/ANSI/HTML/"
            "MP4/MKV/WebM/AVI/GIF."))
        m_help.addAction(a)

    # ---------------- параметры ------------------------------------------

    def _connect_params(self):
        deps = [self.cb_charset, self.sp_cols, self.ds_aspect, self.sl_bright,
                self.sl_contrast, self.ck_color, self.ck_invert, self.ck_edges]
        for wd in deps:
            if isinstance(wd, QComboBox):
                wd.currentIndexChanged.connect(self._params_changed)
            elif isinstance(wd, QSpinBox) or isinstance(wd, QDoubleSpinBox):
                wd.valueChanged.connect(self._params_changed)
            elif isinstance(wd, QSlider):
                wd.valueChanged.connect(self._debounce)
            else:
                wd.toggled.connect(self._params_changed)

    def _apply_params(self):
        p = self.project.params
        p.charset = self.cb_charset.currentText()
        p.cols = self.sp_cols.value()
        p.aspect = self.ds_aspect.value()
        p.brightness = self.sl_bright.value() / 100.0
        p.contrast = self.sl_contrast.value() / 100.0
        p.color = self.ck_color.isChecked()
        p.invert = self.ck_invert.isChecked()
        p.edge_mode = self.ck_edges.isChecked()
        p.bg = self._bg
        p.fg_default = self._fg
        # при изменении параметров сбрасываем кэш кадров видео и помечаем,
        # что нужна переконвертация (для видео — в фоне)
        self.frames_cache.clear()
        C.clear_cache()
        if self.project.kind == "video" and not self._busy:
            self._need_reconvert = True

    def _maybe_reconvert_video(self):
        if getattr(self, "_need_reconvert", False) and self.project.kind == "video":
            self._need_reconvert = False
            dur = max(1.0, self.project.duration or 1e9)
            n = min(int(dur * self.project.fps), self.MAX_PREVIEW_FRAMES) \
                if dur < 1e8 else self.MAX_PREVIEW_FRAMES
            self._start_conversion_async(max(1, n))

    _debounce_timer = None

    def _debounce(self):
        if self._debounce_timer is None:
            self._debounce_timer = QTimer(self)
            self._debounce_timer.setSingleShot(True)
            self._debounce_timer.timeout.connect(self._params_changed)
        self._debounce_timer.start(250)

    def _params_changed(self):
        self._apply_params()
        if getattr(self, "_need_reconvert", False):
            # дождёмся окончания debounce-серии изменений: переконвертация
            # стартует из refresh_preview ниже по таймеру
            self._reconv_timer = QTimer(self)
            self._reconv_timer.setSingleShot(True)
            self._reconv_timer.timeout.connect(self._maybe_reconvert_video)
            self._reconv_timer.start(600)
            self._need_reconvert = False
        self.refresh_preview()

    def _zoom_changed(self, v):
        self.pixel_size = v
        self.refresh_preview(force=True)

    def _pick_color(self, which):
        col = QColorDialog.getColor(QColor(*self._bg if which == "bg" else self._fg), self)
        if col.isValid():
            if which == "bg":
                self._bg = (col.red(), col.green(), col.blue())
            else:
                self._fg = (col.red(), col.green(), col.blue())
            self._params_changed()

    # ---------------- слои текста ----------------------------------------

    def add_layer(self):
        ov = C.OverlayText(text="Ваш текст")
        self.project.overlays.append(ov)
        self.layer_list.addItem(f"Слой {len(self.project.overlays)}")
        self.layer_list.setCurrentRow(len(self.project.overlays) - 1)
        self.refresh_preview()

    def del_layer(self):
        i = self.layer_list.currentRow()
        if 0 <= i < len(self.project.overlays):
            self.project.overlays.pop(i)
            self.layer_list.takeItem(i)
            self._sync_layer_fields(silent=True)
            self.refresh_preview()

    def _current_layer(self):
        i = self.layer_list.currentRow()
        if 0 <= i < len(self.project.overlays):
            return self.project.overlays[i]
        return None

    def _layer_selected(self, row):
        self._sync_layer_fields(silent=True)
        self.refresh_preview()

    def _sync_layer_fields(self, silent=False):
        ov = self._current_layer()
        widgets = [self.txt_edit, self.sl_x, self.sl_y, self.sl_size,
                   self.cb_align, self.cb_valign, self.ck_outline,
                   self.ck_layer_on, self.sp_anchor]
        for wd in widgets:
            wd.blockSignals(True)
        if ov:
            self.txt_edit.setPlainText(ov.text)
            self.sl_x.setValue(int(ov.x_frac * 100))
            self.sl_y.setValue(int(ov.y_frac * 100))
            self.sl_size.setValue(max(2, min(40, int(ov.size_frac * 100))))
            self.cb_align.setCurrentText(ov.align)
            self.cb_valign.setCurrentText(ov.valign)
            self.ck_outline.setChecked(ov.outline)
            self.ck_layer_on.setChecked(ov.enabled)
            self.sp_anchor.setValue(ov.anchor_frame)
            self._ov_color = tuple(ov.color)
        else:
            self.txt_edit.setPlainText("")
            self.ck_layer_on.setChecked(False)
        for wd in widgets:
            wd.blockSignals(False)
        if not silent:
            self.refresh_preview()

    def _layer_toggled(self, on):
        ov = self._current_layer()
        if ov:
            ov.enabled = on
            self.refresh_preview()

    def _text_changed(self):
        ov = self._current_layer()
        if ov:
            ov.text = self.txt_edit.toPlainText()
            self._debounce_refresh()

    def _geom_changed(self):
        ov = self._current_layer()
        if ov:
            ov.x_frac = self.sl_x.value() / 100.0
            ov.y_frac = self.sl_y.value() / 100.0
            ov.size_frac = self.sl_size.value() / 100.0
            ov.align = self.cb_align.currentText()
            ov.valign = self.cb_valign.currentText()
            ov.outline = self.ck_outline.isChecked()
            ov.anchor_frame = self.sp_anchor.value()
            self._debounce_refresh()

    def _pick_overlay_color(self):
        col = QColorDialog.getColor(QColor(*self._ov_color), self)
        if col.isValid():
            self._ov_color = (col.red(), col.green(), col.blue())
            ov = self._current_layer()
            if ov:
                ov.color = self._ov_color
                self.refresh_preview()

    _refresh_timer = None

    def _debounce_refresh(self):
        if self._refresh_timer is None:
            self._refresh_timer = QTimer(self)
            self._refresh_timer.setSingleShot(True)
            self._refresh_timer.timeout.connect(self.refresh_preview)
        self._refresh_timer.start(150)

    # ---------------- открытие файлов ------------------------------------

    def open_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Открыть картинку", "",
            "Изображения (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tiff *.ppm);;Все файлы (*)")
        if path:
            self.load_source(path, "image")

    def open_video(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Открыть видео", "",
            "Видео (*.mp4 *.mkv *.avi *.mov *.webm *.m4v *.gif *.flv *.wmv *.mpg *.mpeg);;Все файлы (*)")
        if path:
            self.load_source(path, "video")

    def new_blank(self):
        self.stop_play()
        self.project = C.make_blank_project()
        self.src_label.setText("Пустой холст — добавьте текст во вкладке «Редактор текста»")
        self.slider.setEnabled(False)
        self.layer_list.clear()
        self.add_layer()
        self.refresh_preview()

    def load_source(self, path, kind):
        if kind == "video" and not C.find_ffmpeg():
            QMessageBox.critical(self, "Ошибка", "Не найден ffmpeg — видео недоступно.")
            return
        self.stop_play()
        self._conv_token += 1
        C.clear_cache()
        self.frames_cache.clear()
        self.video_frames = []
        self.project = C.Project(source_path=path, kind=kind)
        self.current_frame = 0
        self.src_label.setText(f"{os.path.basename(path)}  ({kind})")
        self._sync_layer_fields(silent=True)

        if kind == "video":
            ff = C.find_ffmpeg()
            info = C.video_info(path, ff)
            fps = max(1.0, min(info["fps"], 30.0))
            dur = info["duration"] or 0
            self.project.duration = dur
            n = int(dur * fps) if dur else 0
            if n > self.MAX_PREVIEW_FRAMES or n == 0:
                fps = max(1.0, min(fps, self.MAX_PREVIEW_FRAMES / max(dur, 1)))
                n = int(dur * fps) if dur else self.MAX_PREVIEW_FRAMES
            n = max(1, min(n or self.MAX_PREVIEW_FRAMES, self.MAX_PREVIEW_FRAMES))
            self.project.fps = fps
            self.exp_fps.setValue(min(60, round(fps)))
            self.slider.setEnabled(True)
            self.slider.setRange(0, max(0, n - 1))
            self.status.showMessage(f"Видео: ~{n} ASCII-кадров при {fps:.1f} fps. Идёт конвертация…")
            self._start_conversion_async(n)
        else:
            self.slider.setEnabled(False)
            self.refresh_preview()

    def _start_conversion_async(self, n):
        if self._busy:
            return
        self._busy = True
        self.progress.setVisible(True)
        self.progress.setRange(0, n)
        sig = WorkerSignals()
        sig.progress.connect(self._conv_progress)
        sig.finished.connect(self._conv_done)
        sig.error.connect(self._conv_error)

        path = self.project.source_path
        fps = self.project.fps
        params = self.project.params
        token = [self._conv_token]

        def run():
            try:
                ff = C.find_ffmpeg()
                frames = []
                for i, img in enumerate(C.iter_video_frames(path, ff, fps)):
                    frames.append(C.frame_to_ascii(img, params))
                    sig.progress.emit(i + 1, n)
                if token[0] == self._conv_token:      # проект не менялся
                    self.video_frames = frames
                sig.finished.emit(f"Конвертировано кадров: {len(frames)}")
            except Exception as e:
                sig.error.emit(f"{e}\n{traceback.format_exc()}")

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def _conv_progress(self, done, total):
        self.progress.setValue(done)

    def _conv_done(self, msg):
        self._busy = False
        self.progress.setVisible(False)
        if self.project.kind != "video":
            return
        n = len(self.video_frames)
        self.slider.setEnabled(n > 0)
        self.slider.setRange(0, max(0, n - 1))
        self.status.showMessage(msg)
        self.refresh_preview(force=True)

    def _conv_error(self, msg):
        self._busy = False
        self.progress.setVisible(False)
        QMessageBox.critical(self, "Ошибка конвертации", msg.splitlines()[0])

    # ---------------- воспроизведение ------------------------------------

    def toggle_play(self):
        if self.project.kind != "video":
            self.status.showMessage("Проигрывание доступно только для видео")
            return
        if self.playing:
            self.stop_play()
        else:
            self.playing = True
            self.btn_play.setText("⏸ Пауза")
            self.timer.start(int(1000 / max(self.project.fps, 1)))

    def stop_play(self):
        self.playing = False
        self.timer.stop()
        self.btn_play.setText("▶ Играть")

    def _tick(self):
        n = self.slider.maximum() + 1
        if n <= 0:
            return
        self.current_frame = (self.current_frame + 1) % n
        self.slider.setValue(self.current_frame)

    def seek(self, d):
        if self.project.kind == "video":
            n = max(1, self.slider.maximum() + 1)
            self.current_frame = (self.current_frame + d) % n
            self.slider.setValue(self.current_frame)

    def _slider_moved(self, v):
        if v != self.current_frame:
            self.current_frame = v
            if self.project.kind == "video":
                self.refresh_preview()

    # ---------------- отрисовка ------------------------------------------

    def _get_frame_data(self):
        if self.project.kind == "video":
            frames = self.video_frames
            if not frames:
                return [], None
            i = max(0, min(self.current_frame, len(frames) - 1))
            return frames[i]
        if self.project.kind == "image":
            key = self.project.source_path
            hit = self.frames_cache.get(key)
            if hit is None:
                img = C.load_image(self.project.source_path)
                hit = C.frame_to_ascii(img, self.project.params)
                self.frames_cache[key] = hit
            return hit
        return [], None

    def refresh_preview(self, force=False):
        if self._busy:
            return
        try:
            rows, colors = self._get_frame_data()
            img = C.render_frame(rows, colors, self.project.params,
                                 self.project.overlays,
                                 pixel_size=self.pixel_size,
                                 current_frame=self.current_frame,
                                 font_path=self._font_path)
            self.preview.show_pil(img)
            total = max(1, self.slider.maximum() + 1) if self.project.kind == "video" else 1
            self.frame_label.setText(f"{self.current_frame + 1} / {total}")
        except Exception as e:
            self.preview.setText(f"Ошибка: {e}")
            self.status.showMessage(str(e))

    # ---------------- сохранение -----------------------------------------

    def export_current(self, fmt):
        if self.project.kind == "video" and not self.video_frames:
            QMessageBox.warning(self, "Подождите", "Видео ещё конвертируется.")
            return
        filters = {
            "png": "PNG (*.png)", "jpg": "JPEG (*.jpg *.jpeg)",
            "bmp": "BMP (*.bmp)", "webp": "WEBP (*.webp)", "tif": "TIFF (*.tif *.tiff)",
            "txt": "Текст ASCII (*.txt)", "ans": "ANSI-цвет (*.txt *.ans)",
            "html": "HTML (*.html)",
        }
        base = os.path.splitext(os.path.basename(self.project.source_path))[0] or "ascii"
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить", f"{base}.{fmt}",
                                              ";;".join(filters.values()))
        if not path:
            return
        try:
            rows, colors = self._get_frame_data()
            if fmt in ("txt", "ans"):
                text = ("\n".join(rows) + "\n") if fmt == "txt" \
                    else C.ascii_to_ansi(rows, colors, self.project.params)
                # добавим пользовательские слои как обычный текст снизу? — нет: txt = чистый ascii
                C.save_text(path, text)
            elif fmt == "html":
                html = self._rows_to_html(rows, colors)
                C.save_text(path, html)
            else:
                img = C.render_frame(rows, colors, self.project.params,
                                     self.project.overlays,
                                     pixel_size=max(10, self.pixel_size * 2),
                                     current_frame=self.current_frame,
                                     font_path=self._font_path)
                C.save_image(path, img)
            self.status.showMessage(f"Сохранено: {path}")
            QMessageBox.information(self, "Готово", f"Сохранено:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Ошибка сохранения", str(e))

    def _rows_to_html(self, rows, colors):
        p = self.project.params
        bg = "#%02x%02x%02x" % tuple(int(v) for v in p.bg)
        out = ['<html><head><meta charset="utf-8"><style>',
               'body{background:%s;} pre{font-family:monospace;line-height:1.05;}'
               '</style></head><body><pre>' % bg]
        for r, line in enumerate(rows):
            if colors is None:
                out.append(line.replace("&", "&amp;").replace("<", "&lt;"))
                continue
            buf, prev = [], None
            for cidx, ch in enumerate(line):
                col = tuple(int(v) for v in colors[r, cidx]) if cidx < colors.shape[1] else tuple(p.fg_default)
                if col != prev:
                    if buf:
                        out.append('<span style="color:#%02x%02x%02x">%s</span>' % (prev + ("".join(buf),)))
                        buf = []
                    prev = col
                buf.append(ch.replace("&", "&amp;").replace("<", "&lt;"))
            if buf:
                out.append('<span style="color:#%02x%02x%02x">%s</span>' % (prev + ("".join(buf),)))
            out.append("\n")
        out.append("</pre></body></html>")
        return "".join(out)

    def export_video(self, ext):
        ff = C.find_ffmpeg()
        if not ff:
            QMessageBox.critical(self, "Ошибка", "Не найден ffmpeg.")
            return
        if self.project.kind == "video" and not self.video_frames:
            QMessageBox.warning(self, "Подождите", "Видео ещё конвертируется.")
            return
        base = os.path.splitext(os.path.basename(self.project.source_path))[0] or "ascii"
        path, _ = QFileDialog.getSaveFileName(self, f"Сохранить {ext.upper()}",
                                              f"{base}_ascii.{ext}",
                                              f"{ext.upper()} (*.{ext})")
        if not path:
            return
        fps = self.exp_fps.value()
        crf = self.exp_quality.value()
        maxf = self.exp_maxframes.value()
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.status.showMessage(f"Экспорт {ext.upper()}…")
        QApplication.processEvents()

        pr = self.project
        overlays = list(pr.overlays)
        params = pr.params
        frames_snapshot = list(self.video_frames)
        ps = max(8, self.pixel_size)
        anchor = self.current_frame

        sig = WorkerSignals()

        def done(msg):
            self.progress.setVisible(False)
            self.status.showMessage(msg)
            QMessageBox.information(self, "Готово", msg)

        sig.finished.connect(done)
        sig.error.connect(lambda m: (self.progress.setVisible(False),
                                     QMessageBox.critical(self, "Ошибка экспорта", m.splitlines()[0])))

        def run():
            try:
                if pr.kind == "video":
                    frames = list(frames_snapshot)[:maxf]
                else:
                    img = C.load_image(pr.source_path) if pr.kind == "image" else None
                    one = C.frame_to_ascii(img, params) if img else ([], None)
                    frames = [one] * int(max(1, round(fps * 3)))  # 3 секунды

                first_rows, first_col = frames[0]
                probe = C.render_frame(first_rows, first_col, params, [], pixel_size=ps)
                size = probe.size
                if ext == "gif":
                    tmpdir = tempfile.mkdtemp(prefix="ascii_gif_")
                    for i, (rows, colors) in enumerate(frames):
                        im = C.render_frame(rows, colors, params, overlays,
                                            pixel_size=ps, current_frame=i)
                        im.save(os.path.join(tmpdir, f"frame_{i:05d}.png"))
                    C.export_video(tmpdir, path, fps, ff, codec="gif")
                else:
                    proc, write, close = C.open_video_writer(path, fps, ff, size, crf)
                    try:
                        for i, (rows, colors) in enumerate(frames):
                            im = C.render_frame(rows, colors, params, overlays,
                                                pixel_size=ps, current_frame=i)
                            write(np.asarray(im))
                    finally:
                        close()
                sig.finished.emit(f"Сохранено: {path}")
            except Exception as e:
                sig.error.emit(f"{e}\n{traceback.format_exc()}")

        self._exp_thread = threading.Thread(target=run, daemon=True)
        self._exp_thread.start()


def main():
    app = QApplication([])
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    win = MainWindow()
    win.show()
    raise SystemExit(app.exec())


if __name__ == "__main__":
    main()
