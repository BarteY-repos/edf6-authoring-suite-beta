#pragma once

#include "core/os/thread.h"
#include "core/templates/hash_map.h"
#include "core/templates/hash_set.h"
#include "core/templates/safe_refcount.h"
#include "scene/gui/box_container.h"
#include "scene/resources/texture.h"

#include "../core/edf6_native_map_preview.h"

class Button;
class FileDialog;
class HSlider;
class ItemList;
class Label;
class LineEdit;
class OptionButton;
class Node3D;
class Texture2D;

// Content browser for the ASSETS drawer (Unreal/Unity style): a tile grid with
// thumbnails. "Map models" lists the models used by the open map (native preview
// placements), one tile per model with its placement count; thumbnails come from
// Godot's mesh preview generator, rendered from the already decoded meshes, so no
// game file is read or written here. "Mission resources" shows the existing
// mission resource workspace (handed in by the plugin).
class EDF6ContentBrowser : public VBoxContainer {
    GDCLASS(EDF6ContentBrowser, VBoxContainer);

    struct ModelEntry {
        String stem;
        String kind;
        Vector<ObjectID> placements;
        ObjectID mesh_instance;
        Ref<Texture2D> thumbnail;
        bool thumbnail_queued = false;
    };
    struct ModelOrder {
        bool operator()(const ModelEntry &a, const ModelEntry &b) const {
            if (a.placements.size() != b.placements.size()) return a.placements.size() > b.placements.size();
            return a.stem.naturalnocasecmp_to(b.stem) < 0;
        }
    };

    Button *source_map_button = nullptr;
    Button *source_mission_button = nullptr;
    Button *source_library_button = nullptr;
    Control *library_bar = nullptr;
    FileDialog *local_model_dialog = nullptr;
    OptionButton *library_map = nullptr;
    Array library;
    bool library_mode = false;
    LineEdit *search_edit = nullptr;
    HSlider *size_slider = nullptr;
    Label *count_label = nullptr;
    Button *refresh_button = nullptr;
    ItemList *tiles = nullptr;
    Label *info_label = nullptr;
    Control *map_view = nullptr;
    Control *mission_view = nullptr;

    Vector<ModelEntry> models;
    HashMap<String, int> model_index;
    ObjectID scanned_context;
    int focus_cycle = 0;
    String focus_cycle_stem;

    HashMap<String, Ref<Texture2D>> library_thumbnails; // "<family>_<index>"
    HashSet<String> library_tried;
    Thread thumbnail_thread;
    SafeFlag thumbnail_done;
    Vector<Ref<EDF6NativeMapPreview>> thumbnail_previews;
    Vector<String> thumbnail_keys;
    Vector<int> thumbnail_indices;
    String thumbnail_python, thumbnail_work;
    List<String> thumbnail_args;
    static void _thumbnail_job(void *p_self);
    void _process_library();
    void _library_thumbnail_ready(const String &p_path, const Ref<Texture2D> &p_preview, const Ref<Texture2D> &p_small, const String &p_key);
    void _library_thumbnail_show(const String &p_key, const Ref<Texture2D> &p_texture);

    void _source_pressed(bool p_map);
    void _library_pressed();
    void _library_import_pressed();
    void _library_import_selected(const String &p_mac);
    void _rebuild_library();
    void _library_selected(int p_item);
    void _library_place(bool p_replace);
    void _library_surroundings();
    void _search_changed(const String &p_text);
    void _size_changed(double p_value);
    void _rebuild_tiles();
    void _tile_selected(int p_index);
    void _tile_activated(int p_index);
    void _thumbnail_ready(const String &p_path, const Ref<Texture2D> &p_preview, const Ref<Texture2D> &p_small, const String &p_stem);
    void _queue_visible_thumbnails();
    static Node *_find_native_context(Node *p_root);

protected:
    void _notification(int p_what);
    static void _bind_methods();

public:
    void set_mission_view(Control *p_view);
    void refresh_map_models(bool p_force = false);
    void show_map_models();
    void apply_source();

    EDF6ContentBrowser();
    ~EDF6ContentBrowser() override;
};
