#pragma once

#include "core/string/ustring.h"
#include "core/templates/vector.h"
#include "core/variant/dictionary.h"

class Node;
class EDF6MissionProject3D;

class EDF6MissionACImporter {
public:
    struct Span {
        int start = 0;
        int end = 0;
    };

    struct Arg {
        String text;
        Span span;
    };

    struct FunctionBlock {
        String name;
        Span signature_span;
        Span body_span;
    };

    struct Call {
        String id;
        String function;
        Span function_span;
        String receiver;
        Span receiver_span;
        String assignment_declaration_type;
        Span assignment_declaration_span;
        String assignment_target;
        Span assignment_target_span;
        String assignment_operator;
        Span assignment_operator_span;
        // R15H4: for semantic methods chained after another call, retain the
        // producing call identity so unassigned Create*().Method() chains can
        // still bind to the imported handle entity.
        String chain_parent_call_id;
        Span span;
        Span statement_span;
        Vector<Arg> args;
        String body;
        String classification;
        String semantic_type;
        Vector<String> arg_names;
    };

    struct EventRegistration {
        String id;
        String event_call_id;
        String handler;
        String display_name;
        String event_type;
        String check_mode;
        String factor_count_literal;
        Vector<String> factor_call_ids;
        Span span;
    };

    struct ImportResult {
        bool valid = false;
        String error;
        String source_path;
        String source_sha256;
        String source_text;
        Vector<FunctionBlock> functions;
        Vector<Call> calls;
        Vector<EventRegistration> events;
        int recognized_call_count = 0;
        int raw_call_count = 0;
    };

    struct SceneImportResult {
        bool ok = false;
        String error;
        EDF6MissionProject3D *project = nullptr;
        int entities = 0;
        int events = 0;
        int factors = 0;
        int actions = 0;
        int raw_calls = 0;
        int event_edges = 0;
    };

    struct PatchExportResult {
        bool ok = false;
        String error;
        String output_path;
        String source_sha256;
        String output_sha256;
        int patch_count = 0;
        int preload_patch_count = 0;
        int copied_statements = 0;
        int deleted_statements = 0;
        int map_patch_count = 0;
        Vector<String> patch_notes; // property: source text -> replacement
    };

    // What was copied (Ctrl+D) or deleted in the scene of an imported mission, against a fresh import of its source.
    // A copy has the same source binding as its original; the first one in the scene tree is the original.
    struct SceneChanges {
        bool known = false; // false: the scene was made by an older importer, nothing is compared
        String error;
        Vector<Node *> copies;
        Vector<String> copy_points; // name of the copy's own RMPA spawn point; empty: the copy has no point of its own
        Vector<bool> copy_point_is_new;
        Vector<String> deleted_bindings;
        Vector<String> deleted_names;
        Vector<bool> deleted_groups;
        Vector<String> deleted_points;
    };

    static SceneChanges scene_changes(EDF6MissionProject3D *p_project, const ImportResult &p_source);
    static ImportResult parse_text(const String &p_text);
    static ImportResult parse_file(const String &p_path);
    static SceneImportResult import_into_scene(const ImportResult &p_import, Node *p_scene_root);
    static PatchExportResult export_patched_file(EDF6MissionProject3D *p_project, const String &p_output_path);

    static Dictionary make_call_binding(const Call &p_call, const Vector<String> &p_property_names = Vector<String>(), const Vector<int> &p_arg_indices = Vector<int>());
    static String binding_json(const Dictionary &p_binding);

private:
    static bool _is_ident_start(char32_t p_c);
    static bool _is_ident_char(char32_t p_c);
    static bool _is_ws(char32_t p_c);
    static int _skip_ws(const String &p_text, int p_i, int p_end);
    static int _skip_string_or_comment(const String &p_text, int p_i, int p_end);
    static int _match_balanced(const String &p_text, int p_open, char32_t p_open_ch, char32_t p_close_ch, int p_end, bool &r_ok);
    static Span _arg_expression_span(const String &p_text, int p_start, int p_end);
    static Vector<Arg> _split_args(const String &p_text, int p_start, int p_end);
    static int _statement_start(const String &p_text, int p_pos, int p_floor);
    static int _statement_end(const String &p_text, int p_pos, int p_ceiling);
    static void _classify(const String &p_function, const String &p_receiver, String &r_classification, String &r_semantic_type, Vector<String> &r_arg_names);
    static Vector<FunctionBlock> _find_functions(const String &p_text);
    static Vector<Call> _find_calls(const String &p_text, const Vector<FunctionBlock> &p_functions);
    static Vector<EventRegistration> _find_events(const String &p_text, const Vector<Call> &p_calls);
    static String _unquote(const String &p_text);
    static String _assignment_target(const String &p_text, int p_statement_start, int p_call_start, Span &r_span);
    static String _assignment_operator(const String &p_text, int p_statement_start, int p_call_start, Span &r_span);
    static String _slug(const String &p_text);
    static String _map_family_from_path(const String &p_path);
    static bool _parse_bool(const String &p_text, bool p_default = false);
    static int _parse_int(const String &p_text, int p_default = 0);
    static float _parse_float(const String &p_text, float p_default = 0.0f);
    static int _parse_team(const String &p_text, int p_default = 1);
    static int _parse_difficulty(const String &p_text, int p_default = 1);
};
