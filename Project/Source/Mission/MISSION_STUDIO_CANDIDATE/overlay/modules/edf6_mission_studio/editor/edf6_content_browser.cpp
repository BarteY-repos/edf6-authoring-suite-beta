#include "edf6_content_browser.h"
#include "edf6_favorites.h"
#include "edf6_tool_log.h"
#include "../core/edf6_native_map_preview.h"
#include "core/config/project_settings.h"
#include "core/io/dir_access.h"
#include "core/io/file_access.h"
#include "core/os/os.h"
#include "edf6_folders.h"
#include "edf6_native_model_library.h"
#include "scene/gui/scroll_bar.h"
#include "scene/resources/image_texture.h"

#include "core/object/callable_mp.h"
#include "core/object/class_db.h"
#include "editor/editor_interface.h"
#include "editor/editor_node.h"
#include "editor/inspector/editor_resource_preview.h"
#include "editor/scene/3d/node_3d_editor_plugin.h"
#include "scene/3d/mesh_instance_3d.h"
#include "scene/gui/button.h"
#include "scene/gui/file_dialog.h"
#include "scene/gui/item_list.h"
#include "scene/gui/label.h"
#include "scene/gui/line_edit.h"
#include "scene/gui/option_button.h"
#include "scene/gui/slider.h"
#include "scene/resources/mesh.h"

static const int EDF6_TILE_DEFAULT = 96;

EDF6ContentBrowser::EDF6ContentBrowser() {
    set_name("EDF6ContentBrowser");
    set_auto_translate_mode(AUTO_TRANSLATE_MODE_DISABLED);
    set_h_size_flags(SIZE_EXPAND_FILL);
    set_v_size_flags(SIZE_EXPAND_FILL);

    HBoxContainer *bar = memnew(HBoxContainer);
    add_child(bar);
    Ref<ButtonGroup> group;
    group.instantiate();
    source_map_button = memnew(Button);
    source_map_button->set_text("Map models");
    source_map_button->set_tooltip_text("Models used by the open map, one tile per model. Click: show placements. Double-click: jump to the next placement of that model.");
    source_map_button->set_toggle_mode(true);
    source_map_button->set_button_group(group);
    source_map_button->set_pressed(true);
    source_map_button->connect(SNAME("pressed"), callable_mp(this, &EDF6ContentBrowser::_source_pressed).bind(true));
    bar->add_child(source_map_button);
    source_mission_button = memnew(Button);
    source_mission_button->set_text("Mission resources");
    source_mission_button->set_tooltip_text("EDF6 object resources that missions can spawn (enemies, allies, vehicles).");
    source_mission_button->set_toggle_mode(true);
    source_mission_button->set_button_group(group);
    source_mission_button->connect(SNAME("pressed"), callable_mp(this, &EDF6ContentBrowser::_source_pressed).bind(false));
    bar->add_child(source_mission_button);
    source_library_button = memnew(Button);
    source_library_button->set_text("All maps");
    source_library_button->set_tooltip_text("Every model of every game map. Double-click, then click in the 3D view of an editable map to put it there.");
    source_library_button->set_toggle_mode(true);
    source_library_button->set_button_group(group);
    source_library_button->connect(SNAME("pressed"), callable_mp(this, &EDF6ContentBrowser::_library_pressed));
    bar->add_child(source_library_button);
    search_edit = memnew(LineEdit);
    search_edit->set_placeholder("Search models");
    search_edit->set_clear_button_enabled(true);
    search_edit->set_h_size_flags(SIZE_EXPAND_FILL);
    search_edit->set_custom_minimum_size(Size2(160, 0));
    search_edit->connect(SNAME("text_changed"), callable_mp(this, &EDF6ContentBrowser::_search_changed));
    bar->add_child(search_edit);
    count_label = memnew(Label);
    bar->add_child(count_label);
    size_slider = memnew(HSlider);
    size_slider->set_min(48);
    size_slider->set_max(192);
    size_slider->set_step(8);
    size_slider->set_value(EDF6_TILE_DEFAULT);
    size_slider->set_custom_minimum_size(Size2(110, 0));
    size_slider->set_v_size_flags(SIZE_SHRINK_CENTER);
    size_slider->set_tooltip_text("Tile size");
    size_slider->connect(SNAME("value_changed"), callable_mp(this, &EDF6ContentBrowser::_size_changed));
    bar->add_child(size_slider);
    refresh_button = memnew(Button);
    refresh_button->set_text("Refresh");
    refresh_button->set_tooltip_text("Re-read the models of the open map.");
    refresh_button->connect(SNAME("pressed"), callable_mp(this, &EDF6ContentBrowser::refresh_map_models).bind(true));
    bar->add_child(refresh_button);

    VBoxContainer *map_box = memnew(VBoxContainer);
    map_box->set_v_size_flags(SIZE_EXPAND_FILL);
    map_view = map_box;
    add_child(map_box);
    tiles = memnew(ItemList);
    tiles->set_icon_mode(ItemList::ICON_MODE_TOP);
    tiles->set_max_columns(0);
    tiles->set_same_column_width(true);
    tiles->set_max_text_lines(2);
    tiles->set_text_overrun_behavior(TextServer::OVERRUN_TRIM_ELLIPSIS);
    tiles->set_v_size_flags(SIZE_EXPAND_FILL);
    tiles->set_custom_minimum_size(Size2(0, 200));
    tiles->connect(SNAME("item_selected"), callable_mp(this, &EDF6ContentBrowser::_tile_selected));
    tiles->connect(SNAME("item_activated"), callable_mp(this, &EDF6ContentBrowser::_tile_activated));
    tiles->set_meta("edf6_models", true);
    EDF6Favorites::attach(map_box, tiles, search_edit);
    map_box->add_child(tiles);
    HBoxContainer *place_bar = memnew(HBoxContainer);
    library_bar = place_bar;
    place_bar->set_visible(false);
    library_map = memnew(OptionButton);
    library_map->set_tooltip_text("The map the model is taken from. Models of the same name can differ between maps.");
    library_map->set_custom_minimum_size(Size2(260, 0));
    place_bar->add_child(library_map);
    Button *place_button = memnew(Button);
    place_button->set_text("Place");
    place_button->set_tooltip_text("The model follows the mouse over the map: click puts it, Shift+click puts more, R turns, Esc cancels.");
    place_button->connect(SNAME("pressed"), callable_mp(this, &EDF6ContentBrowser::_library_place).bind(false));
    place_bar->add_child(place_button);
    Button *swap_button = memnew(Button);
    swap_button->set_text("Replace Selected");
    swap_button->set_tooltip_text("Puts the model in place of every selected object.");
    swap_button->connect(SNAME("pressed"), callable_mp(this, &EDF6ContentBrowser::_library_place).bind(true));
    place_bar->add_child(swap_button);
    Button *surr_button = memnew(Button);
    surr_button->set_text("Add Surroundings");
    surr_button->set_tooltip_text("Insert all distant-view surroundings (planes, horizon cityscapes) from the chosen map at their game positions.");
    surr_button->connect(SNAME("pressed"), callable_mp(this, &EDF6ContentBrowser::_library_surroundings));
    place_bar->add_child(surr_button);
    Button *import_button = memnew(Button);
    import_button->set_text("Import Native Models...");
    import_button->set_tooltip_text("Select a MAC family or a standalone MAPB/MAPO model package with MAD and RAB or loose MDB/DDS files.");
    import_button->connect(SNAME("pressed"), callable_mp(this, &EDF6ContentBrowser::_library_import_pressed));
    place_bar->add_child(import_button);
    map_box->add_child(place_bar);
    local_model_dialog = memnew(FileDialog);
    local_model_dialog->set_access(FileDialog::ACCESS_FILESYSTEM);
    local_model_dialog->set_file_mode(FileDialog::FILE_MODE_OPEN_FILE);
    local_model_dialog->add_filter("*.MAC,*.mac", "Native map family");
    local_model_dialog->add_filter("*.MAPB,*.mapb", "Standalone native model package");
    local_model_dialog->connect(SNAME("file_selected"), callable_mp(this, &EDF6ContentBrowser::_library_import_selected));
    add_child(local_model_dialog);
    info_label = memnew(Label);
    info_label->set_text_overrun_behavior(TextServer::OVERRUN_TRIM_ELLIPSIS);
    map_box->add_child(info_label);
    _size_changed(EDF6_TILE_DEFAULT);
}

void EDF6ContentBrowser::_bind_methods() {
    ClassDB::bind_method(D_METHOD("refresh_map_models", "force"), &EDF6ContentBrowser::refresh_map_models, DEFVAL(false));
    ClassDB::bind_method(D_METHOD("show_map_models"), &EDF6ContentBrowser::show_map_models);
}

void EDF6ContentBrowser::_notification(int p_what) {
    if (p_what == NOTIFICATION_VISIBILITY_CHANGED && is_visible_in_tree()) {
        refresh_map_models(false);
        if (library_mode) set_process(true);
    }
    if (p_what == NOTIFICATION_PROCESS) {
        _process_library();
    }
}

void EDF6ContentBrowser::set_mission_view(Control *p_view) {
    mission_view = p_view;
    if (mission_view) {
        if (mission_view->get_parent()) mission_view->get_parent()->remove_child(mission_view);
        add_child(mission_view);
        mission_view->set_visible(source_mission_button->is_pressed());
    }
}

void EDF6ContentBrowser::apply_source() {
    _source_pressed(source_map_button->is_pressed());
}

void EDF6ContentBrowser::show_map_models() {
    source_map_button->set_pressed(true);
    _source_pressed(true);
}

void EDF6ContentBrowser::_library_pressed() {
    _source_pressed(true);
    library_mode = true;
    library_bar->set_visible(true);
    if (library.is_empty() && EDF6NativeModelLibrary::get_singleton()) {
        String error;
        library = EDF6NativeModelLibrary::get_singleton()->get_models(false, error);
        if (!error.is_empty()) info_label->set_text(error);
        if (library.is_empty()) {
            tiles->clear();
            return;
        }
    }
    _rebuild_library();
}

void EDF6ContentBrowser::_library_import_pressed() {
    local_model_dialog->popup_centered_ratio(0.7);
}

void EDF6ContentBrowser::_library_import_selected(const String &p_mac) {
    EDF6NativeModelLibrary *source = EDF6NativeModelLibrary::get_singleton();
    String error;
    if (!source || !source->import_local_family(p_mac, error)) {
        info_label->set_text(error);
        return;
    }
    library = source->get_models(false, error);
    _rebuild_library();
    if (!error.is_empty()) info_label->set_text(error);
}

void EDF6ContentBrowser::_rebuild_library() {
    tiles->clear();
    library_map->clear();
    const PackedStringArray words = search_edit->get_text().strip_edges().to_lower().split(" ", false);
    for (int i = 0; i < library.size(); i++) {
        const Dictionary model = library[i];
        const Array maps = model.get("maps", Array());
        String text = model.get("name", String());
        if (!EDF6Favorites::visible(tiles, "model/" + text.get_basename().to_lower())) continue;
        bool match = true;
        for (const String &word : words) {
            bool hit = text.to_lower().contains(word);
            for (int m = 0; !hit && m < maps.size(); m++) {
                const Dictionary map = maps[m];
                hit = String(map.get("family", String())).to_lower().contains(word) ||
                      String(map.get("label", String())).to_lower().contains(word);
            }
            match = match && hit;
        }
        if (!match) continue;
        const Dictionary first = maps.is_empty() ? Dictionary() : Dictionary(maps[0]);
        const int cached = model_index.has(text.get_basename()) ? model_index[text.get_basename()] : -1;
        const String key = vformat("%s_%d", String(first.get("family", String())), int(first.get("index", -1)));
        const Ref<Texture2D> *shown = library_thumbnails.getptr(key);
        const int item = tiles->add_item(text.get_basename(), shown ? *shown : (cached >= 0 ? models[cached].thumbnail : Ref<Texture2D>()));
        tiles->set_item_metadata(item, i);
        tiles->set_item_tooltip(item, vformat("%s\n%d map(s), most in %s", text, maps.size(), String(first.get("family", String()))));
    }
    count_label->set_text(vformat("%d / %d", tiles->get_item_count(), library.size()));
    set_process(true);
    info_label->set_text("Search by model or map name. Double-click takes a model to the 3D view; Replace Selected swaps the selected objects.");
}

// Pictures of the library: the visible tiles one after another, kept on disk, read by a worker thread so that
// the editor stays free.
static String _thumbnail_dir() {
    const String maps = EDF6Folders::game_maps();
    return (maps.is_empty() ? ProjectSettings::get_singleton()->globalize_path("user://edf6_mission_studio") : maps).path_join("_thumbnails");
}

static Ref<Mesh> _largest_part(const Ref<EDF6NativeMapPreview> &p_preview) {
    Ref<Mesh> best;
    Vector<Ref<Material>> overrides; // must outlive the nodes, or the renderer reports each of them
    if (p_preview.is_null() || !p_preview->is_valid()) return best;
    Node3D *staging = memnew(Node3D);
    if (p_preview->build_preview_hierarchy(staging, nullptr, false)) {
        real_t size = -1.0;
        TypedArray<Node> parts = staging->find_children("*", "MeshInstance3D", true, false);
        for (int i = 0; i < parts.size(); i++) {
            MeshInstance3D *part = Object::cast_to<MeshInstance3D>(parts[i]);
            if (part && part->get_mesh().is_valid() && part->get_mesh()->get_aabb().get_size().length() > size) {
                size = part->get_mesh()->get_aabb().get_size().length();
                best = part->get_mesh();
            }
            for (int k = 0; part && k < part->get_surface_override_material_count(); k++) overrides.push_back(part->get_surface_override_material(k));
        }
    }
    memdelete(staging);
    return best;
}

void EDF6ContentBrowser::_process_library() {
    if (thumbnail_thread.is_started()) {
        if (!thumbnail_done.is_set()) return;
        thumbnail_thread.wait_to_finish();
        for (int k = 0; k < thumbnail_keys.size(); k++) {
            const Ref<Mesh> best = _largest_part(thumbnail_previews[k]);
            if (best.is_valid() && EditorResourcePreview::get_singleton()) {
                EditorResourcePreview::get_singleton()->queue_edited_resource_preview(best, callable_mp(this, &EDF6ContentBrowser::_library_thumbnail_ready).bind(thumbnail_keys[k]));
            }
        }
        thumbnail_previews.clear();
    }
    if (!library_mode || !is_visible_in_tree()) {
        set_process(false);
        return;
    }
    VScrollBar *scroll = tiles->get_v_scroll_bar();
    const Rect2 visible_rect(Point2(0, scroll ? scroll->get_value() : 0.0), tiles->get_size());
    int loaded = 0;
    String batch_family; // one run of the reader opens one map
    thumbnail_keys.clear();
    thumbnail_indices.clear();
    for (int i = 0; i < tiles->get_item_count(); i++) {
        const Rect2 rect = tiles->get_item_rect(i);
        if (rect.position.y + rect.size.y < visible_rect.position.y) continue;
        if (rect.position.y > visible_rect.position.y + visible_rect.size.y || thumbnail_keys.size() >= 12) break;
        const Dictionary model = library[int(tiles->get_item_metadata(i))];
        const Array maps = model.get("maps", Array());
        if (maps.is_empty()) continue;
        const String family = Dictionary(maps[0]).get("family", String());
        const int index = Dictionary(maps[0]).get("index", -1);
        const String key = vformat("%s_%d", family, index);
        if (library_thumbnails.has(key) || library_tried.has(key)) continue;
        const String file = _thumbnail_dir().path_join(key + ".png");
        if (FileAccess::exists(file)) {
            library_tried.insert(key);
            Ref<Image> image;
            image.instantiate();
            if (image->load(file) == OK) _library_thumbnail_show(key, ImageTexture::create_from_image(image));
            if (++loaded >= 8) break;
            continue;
        }
        if (batch_family.is_empty()) batch_family = family;
        if (family != batch_family) continue;
        library_tried.insert(key);
        thumbnail_keys.push_back(key);
        thumbnail_indices.push_back(index);
    }
    if (!thumbnail_keys.is_empty()) {
        String python, script, game, error;
        if (!EDF6NativeModelLibrary::get_tools(python, script, game, error)) {
            set_process(false);
            return;
        }
        const String work = _thumbnail_dir().path_join(".work");
        DirAccess::make_dir_recursive_absolute(work);
        thumbnail_previews.resize(thumbnail_keys.size());
        thumbnail_done.clear();
        thumbnail_args.clear();
        for (const String &arg : { script, String("preview"), String("--family"), batch_family, String("--output"), work, String("--game-dir"), game, String("--index") }) thumbnail_args.push_back(arg);
        for (int index : thumbnail_indices) thumbnail_args.push_back(itos(index));
        if (batch_family.begins_with("LOCAL_")) {
            const String catalog = EDF6NativeModelLibrary::get_singleton()->local_catalog_path(batch_family);
            if (catalog.is_empty()) return;
            thumbnail_args.push_back("--local-catalog");
            thumbnail_args.push_back(catalog);
        }
        thumbnail_python = python;
        thumbnail_work = work;
        thumbnail_thread.start(&EDF6ContentBrowser::_thumbnail_job, this);
    }
}

void EDF6ContentBrowser::_thumbnail_job(void *p_self) {
    EDF6ContentBrowser *self = static_cast<EDF6ContentBrowser *>(p_self);
    String output;
    int code = -1;
    const bool read = EDF6ToolLog::execute(self->thumbnail_python, self->thumbnail_args, &output, &code, true) == OK && code == 0;
    const int count = self->thumbnail_indices.size();
    for (int i = 0; i < count; i++) {
        const String folder = count == 1 ? self->thumbnail_work : self->thumbnail_work.path_join(itos(self->thumbnail_indices[i]));
        const String mac = folder.path_join("MODEL.MAC");
        const String rab = folder.path_join("MODEL.RAB");
        if (read && FileAccess::exists(mac)) self->thumbnail_previews.write[i] = EDF6NativeMapPreview::load_map_from_files(mac, rab);
        if (FileAccess::exists(mac)) DirAccess::remove_absolute(mac);
        if (FileAccess::exists(rab)) DirAccess::remove_absolute(rab);
        if (count > 1) DirAccess::remove_absolute(folder);
    }
    self->thumbnail_done.set();
}

void EDF6ContentBrowser::_library_thumbnail_ready(const String &, const Ref<Texture2D> &p_preview, const Ref<Texture2D> &, const String &p_key) {
    if (p_preview.is_null()) return;
    const Ref<Image> image = p_preview->get_image();
    if (image.is_valid()) image->save_png(_thumbnail_dir().path_join(p_key + ".png"));
    _library_thumbnail_show(p_key, p_preview);
}

void EDF6ContentBrowser::_library_thumbnail_show(const String &p_key, const Ref<Texture2D> &p_texture) {
    library_thumbnails[p_key] = p_texture;
    if (!library_mode) return;
    for (int i = 0; i < tiles->get_item_count(); i++) {
        const Array maps = Dictionary(library[int(tiles->get_item_metadata(i))]).get("maps", Array());
        if (!maps.is_empty() && vformat("%s_%d", String(Dictionary(maps[0]).get("family", String())), int(Dictionary(maps[0]).get("index", -1))) == p_key) {
            tiles->set_item_icon(i, p_texture);
            return;
        }
    }
}

EDF6ContentBrowser::~EDF6ContentBrowser() {
    if (thumbnail_thread.is_started()) thumbnail_thread.wait_to_finish();
}

void EDF6ContentBrowser::_library_selected(int p_item) {
    const Dictionary model = library[int(tiles->get_item_metadata(p_item))];
    const Array maps = model.get("maps", Array());
    library_map->clear();
    for (int m = 0; m < maps.size(); m++) {
        const Dictionary map = maps[m];
        library_map->add_item(vformat("%s (%d)", String(map.get("label", map.get("family", String()))), int(map.get("count", 0))));
    }
    info_label->set_text(vformat("%s: in %d map(s).", String(model.get("name", String())), maps.size()));
}

void EDF6ContentBrowser::_library_place(bool p_replace) {
    EDF6NativeModelLibrary *source = EDF6NativeModelLibrary::get_singleton();
    const PackedInt32Array chosen = tiles->get_selected_items();
    if (!library_mode || !source || chosen.is_empty() || library_map->get_selected() < 0) {
        info_label->set_text("Choose a model first.");
        return;
    }
    const Dictionary model = library[int(tiles->get_item_metadata(chosen[0]))];
    const Array maps = model.get("maps", Array());
    const Dictionary map = maps[library_map->get_selected()];
    const String name = model.get("name", String());
    if (!p_replace) {
        const bool ready = source->begin_place(map["family"], map["index"], name);
        info_label->set_text(ready ? name + ": move the mouse over the map. Click puts it, Shift+click puts more, R turns, Esc cancels." : name + ": " + source->get_last_error());
        return;
    }
    const int done = source->replace_selected(map["family"], map["index"], name);
    info_label->set_text(done > 0 ? vformat("%s: %d object(s) replaced.", name, done) : name + ": " + source->get_last_error());
}

void EDF6ContentBrowser::_library_surroundings() {
    EDF6NativeModelLibrary *source = EDF6NativeModelLibrary::get_singleton();
    const PackedInt32Array chosen = tiles->get_selected_items();
    if (!library_mode || !source || chosen.is_empty() || library_map->get_selected() < 0) {
        info_label->set_text("Select any model from the map whose surroundings you want to insert, then click Add Surroundings.");
        return;
    }
    const Dictionary model = library[int(tiles->get_item_metadata(chosen[0]))];
    const Array maps = model.get("maps", Array());
    const Dictionary map = maps[library_map->get_selected()];
    const String fam = String(map.get("family", String()));
    if (fam.begins_with("LOCAL_")) {
        info_label->set_text("Local families support individual model placement and replacement.");
        return;
    }
    const int added = source->add_map_surroundings(fam);
    info_label->set_text(added > 0 ? vformat("Added %d distant surroundings object(s) from %s.", added, fam) : fam + ": " + source->get_last_error());
}

void EDF6ContentBrowser::_source_pressed(bool p_map) {
    library_mode = false;
    library_bar->set_visible(false);
    map_view->set_visible(p_map);
    if (mission_view) mission_view->set_visible(!p_map);
    search_edit->set_visible(p_map);
    size_slider->set_visible(p_map);
    refresh_button->set_visible(p_map);
    count_label->set_visible(p_map);
    if (p_map) refresh_map_models(false);
}

void EDF6ContentBrowser::_search_changed(const String &) {
    if (library_mode) {
        _rebuild_library();
        return;
    }
    _rebuild_tiles();
}

void EDF6ContentBrowser::_size_changed(double p_value) {
    const int s = (int)p_value;
    tiles->set_fixed_icon_size(Size2i(s, s));
    tiles->set_fixed_column_width(s + 28);
}

Node *EDF6ContentBrowser::_find_native_context(Node *p_root) {
    if (!p_root) return nullptr;
    if (p_root->is_class("EDF6NativeMapContext3D")) return p_root;
    TypedArray<Node> found = p_root->find_children("*", "EDF6NativeMapContext3D", true, false);
    return found.is_empty() ? nullptr : Object::cast_to<Node>(found[0]);
}

void EDF6ContentBrowser::refresh_map_models(bool p_force) {
    if (library_mode) {
        if (p_force && EDF6NativeModelLibrary::get_singleton()) {
            String error;
            const Array fresh = EDF6NativeModelLibrary::get_singleton()->get_models(true, error);
            if (!fresh.is_empty()) library = fresh;
            _rebuild_library();
            if (!error.is_empty()) info_label->set_text(error);
        }
        return;
    }
    EditorInterface *editor = EditorInterface::get_singleton();
    Node *scene_root = editor ? editor->get_edited_scene_root() : nullptr;
    Node *context = _find_native_context(scene_root);
    // Editable imported native scene: placements are EDF6MapObject3D nodes carrying the
    // native asset name; its lighting helper context holds no placements.
    if (scene_root && scene_root->is_class("EDF6MapProject3D")) context = scene_root;
    if (!p_force && context && context->get_instance_id() == scanned_context && !models.is_empty()) {
        return;
    }
    models.clear();
    model_index.clear();
    scanned_context = context ? context->get_instance_id() : ObjectID();
    if (context) {
        // Placement proxies carry "stem"; distant-view backdrops and terrain chunks are
        // not placeable models.
        const bool editable = context->is_class("EDF6MapProject3D");
        TypedArray<Node> nodes = editable ? context->find_children("*", "EDF6MapObject3D", true, false) : context->find_children("Placement_*", "Node3D", true, false);
        for (int i = 0; i < nodes.size(); i++) {
            Node3D *proxy = Object::cast_to<Node3D>(nodes[i]);
            if (!proxy) continue;
            String stem;
            bool is_structure = false;
            if (editable) {
                if (proxy->has_meta(SNAME("edf6_distant_view"))) continue; // backdrops
                const String asset = String(proxy->get_meta(SNAME("edf6_native_asset_name"), String()));
                if (asset.is_empty()) continue;
                stem = asset.get_basename();
                is_structure = asset.get_extension().to_lower() == "mosb"; // read only: no scene data is changed
            } else {
                if (!proxy->has_meta(SNAME("stem")) || proxy->has_meta(SNAME("edf6_distant_view"))) continue;
                if (bool(proxy->get_meta(SNAME("is_field"), false))) continue;
                stem = String(proxy->get_meta(SNAME("stem"), String()));
                is_structure = bool(proxy->get_meta(SNAME("is_mosb"), false));
            }
            if (stem.is_empty()) continue;
            int idx;
            if (model_index.has(stem)) {
                idx = model_index[stem];
            } else {
                ModelEntry entry;
                entry.stem = stem;
                entry.kind = is_structure ? String("structure") : (bool(proxy->get_meta(SNAME("is_tree"), false)) ? String("tree") : String("model"));
                idx = models.size();
                models.push_back(entry);
                model_index.insert(stem, idx);
            }
            ModelEntry &entry = models.write[idx];
            entry.placements.push_back(proxy->get_instance_id());
            if (entry.mesh_instance.is_null()) {
                // Thumbnail mesh: the largest part of the first resolved placement.
                real_t best = -1.0;
                TypedArray<Node> parts = proxy->find_children("*", "MeshInstance3D", true, false);
                for (int p = 0; p < parts.size(); p++) {
                    MeshInstance3D *mi = Object::cast_to<MeshInstance3D>(parts[p]);
                    if (!mi || mi->get_mesh().is_null()) continue;
                    const real_t size = mi->get_mesh()->get_aabb().get_size().length();
                    if (size > best) {
                        best = size;
                        entry.mesh_instance = mi->get_instance_id();
                    }
                }
            }
        }
        // Most used models first, then by name.
        models.sort_custom<ModelOrder>();
        model_index.clear();
        for (int i = 0; i < models.size(); i++) model_index.insert(models[i].stem, i);
    }
    _rebuild_tiles();
}

void EDF6ContentBrowser::_rebuild_tiles() {
    tiles->clear();
    const String needle = search_edit->get_text().strip_edges().to_lower();
    int shown = 0;
    for (int i = 0; i < models.size(); i++) {
        const ModelEntry &entry = models[i];
        if (!EDF6Favorites::visible(tiles, "model/" + entry.stem.to_lower())) continue;
        if (!needle.is_empty() && !entry.stem.to_lower().contains(needle)) continue;
        const int item = tiles->add_item(entry.stem, entry.thumbnail);
        tiles->set_item_metadata(item, entry.stem);
        tiles->set_item_tooltip(item, vformat("%s\n%s, %d placement(s)", entry.stem, entry.kind, entry.placements.size()));
        shown++;
    }
    if (models.is_empty()) {
        info_label->set_text(scanned_context.is_valid() ? "The open map has no placeable models loaded yet. Press Refresh after it finishes loading." : "Open a native map to browse its models (EDF6 menu or Open Native Map).");
    } else {
        info_label->set_text("Click a tile to see its placements; double-click to jump to the next one in the 3D view.");
    }
    count_label->set_text(vformat("%d / %d", shown, models.size()));
    _queue_visible_thumbnails();
}

void EDF6ContentBrowser::_queue_visible_thumbnails() {
    EditorResourcePreview *previews = EditorResourcePreview::get_singleton();
    if (!previews) return;
    for (int i = 0; i < models.size(); i++) {
        ModelEntry &entry = models.write[i];
        if (entry.thumbnail_queued) continue;
        MeshInstance3D *mi = Object::cast_to<MeshInstance3D>(ObjectDB::get_instance(entry.mesh_instance));
        if (!mi || mi->get_mesh().is_null()) continue;
        entry.thumbnail_queued = true;
        previews->queue_edited_resource_preview(mi->get_mesh(), callable_mp(this, &EDF6ContentBrowser::_thumbnail_ready).bind(entry.stem));
    }
}

void EDF6ContentBrowser::_thumbnail_ready(const String &, const Ref<Texture2D> &p_preview, const Ref<Texture2D> &, const String &p_stem) {
    if (!model_index.has(p_stem) || p_preview.is_null()) return;
    models.write[model_index[p_stem]].thumbnail = p_preview;
    for (int i = 0; i < tiles->get_item_count(); i++) {
        if (library_mode ? tiles->get_item_text(i) == p_stem : String(tiles->get_item_metadata(i)) == p_stem) {
            tiles->set_item_icon(i, p_preview);
            break;
        }
    }
}

void EDF6ContentBrowser::_tile_selected(int p_index) {
    if (library_mode) {
        _library_selected(p_index);
        return;
    }
    const String stem = tiles->get_item_metadata(p_index);
    if (!model_index.has(stem)) return;
    const ModelEntry &entry = models[model_index[stem]];
    info_label->set_text(vformat("%s: %s, %d placement(s). Double-click to jump to them one by one.", entry.stem, entry.kind, entry.placements.size()));
}

void EDF6ContentBrowser::_tile_activated(int p_index) {
    if (library_mode) {
        _library_place(false);
        return;
    }
    const String stem = tiles->get_item_metadata(p_index);
    if (!model_index.has(stem) || !Node3DEditor::get_singleton()) return;
    const ModelEntry &entry = models[model_index[stem]];
    if (entry.placements.is_empty()) return;
    if (focus_cycle_stem != stem) {
        focus_cycle_stem = stem;
        focus_cycle = 0;
    }
    const int pick = focus_cycle % entry.placements.size();
    focus_cycle++;
    Node3D *proxy = Object::cast_to<Node3D>(ObjectDB::get_instance(entry.placements[pick]));
    if (!proxy || !proxy->is_inside_tree()) return;
    AABB bounds(proxy->get_global_position() - Vector3(4, 4, 4), Vector3(8, 8, 8));
    if (MeshInstance3D *mi = Object::cast_to<MeshInstance3D>(ObjectDB::get_instance(entry.mesh_instance))) {
        if (mi->get_mesh().is_valid()) bounds = proxy->get_global_transform().xform(mi->get_mesh()->get_aabb());
    }
    Node3DEditorViewport *vp = Node3DEditor::get_singleton()->get_editor_viewport(0);
    if (!vp) return;
    Dictionary state = vp->get_state();
    state["position"] = bounds.get_center();
    state["distance"] = CLAMP(bounds.get_longest_axis_size() * 2.0f, 6.0f, 400.0f);
    vp->set_state(state);
    EditorInterface::get_singleton()->set_main_screen_editor("3D");
    info_label->set_text(vformat("%s: placement %d of %d (%s).", entry.stem, pick + 1, entry.placements.size(), String(proxy->get_name())));
}
