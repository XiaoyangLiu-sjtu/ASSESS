import os
import re
import json
import shutil
import logging
from typing import Optional
from src.utilser import *
from src.evaluator import *
from src.hover import *
from src.opter import *
from src.verifier import *


### file-related functions
def read_jsonl(file_path):
    with open(file_path, "r", encoding="utf-8") as f:
        data = [json.loads(line) for line in f]
    return data


def create_log(log_file):
    log_file.parent.mkdir(parents=True, exist_ok=True)
    log_dir = log_file.parent
    if log_file.exists():
        shutil.copy2(log_file, log_dir / "last_record.log")
        max_index = 0
        for f in log_dir.glob("record_*.log"):
            stem = f.stem
            if stem.startswith("record_"):
                try:
                    num_str = stem.split('_', 1)[1]
                    num = int(num_str)
                    if num > max_index:
                        max_index = num
                except (IndexError, ValueError):
                    pass
        next_index = max_index + 1
        indexed_backup_file = log_dir / f"record_{next_index}.log"
        shutil.copy2(log_file, indexed_backup_file)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(message)s",
        filename=log_file,
        filemode="w"
    )
    return logging.getLogger(__name__)


def parse_query_log(file_path):
    with open(file_path, 'r', encoding='utf-8') as f:
        log_content = f.read()

    query_pattern = re.compile(r"====================Query #(\d+) started.====================(.*?)====================Query #\1 ended.====================", re.DOTALL)
    cost_pattern = re.compile(r"Final choosed node with minimum cost:.*?\n#cost: (\d+)", re.DOTALL)
    extracted_data = []
    for match in query_pattern.finditer(log_content):
        query_index_str, query_content = match.groups()
        query_index = int(query_index_str)
        successful_search = "can be proved by" in query_content
        cost_match = cost_pattern.search(query_content)
        final_cost: Optional[int] = int(cost_match.group(1)) if cost_match else None
        extracted_data.append({
            'index': query_index,
            'successful_search': successful_search,
            'final_ted': final_cost
        })
    return extracted_data


# opt-related functions
def normalize_formal_stmt(formal_stmt):
    cleaned = re.sub(r"\s+", " ", formal_stmt).strip()
    pattern = r":=\s*(?:by\s*sorry|by|sorry)?\s*$"
    final_stmt = re.sub(pattern, ":= by sorry", cleaned)    
    return final_stmt


def build_opt(pool, header_list, formal_statement_list, informal_statement_list, extract_path=None, processed_path=None, opt_path=None, png_path=None):
    processor = HoverProcessor()
    builder = OPTBuilder()
    visualizer = OPTVisualizer()
    path_templates = [extract_path, processed_path, opt_path, png_path]
    tree_result_list = []

    formal_statement_list = [normalize_formal_stmt(expr) for expr in formal_statement_list]
    snippets = [header.replace("import Mathlib\n", "").replace("import Mathlib", "") + "\n" + formal_statement for header, formal_statement in zip(header_list, formal_statement_list)]
    output_files = [extract_path.replace("index", str(index + 1)) if extract_path else None for index in range(len(snippets))]
    os.makedirs(os.path.dirname(extract_path), exist_ok=True) if extract_path else None    
    # try:
    #     extract_result_list = [read_jsonl(path) for path in output_files]
    # except:
    #     extract_result_list = pool.process_all(code_snippets=snippets, out_paths=output_files)
    extract_result_list = pool.process_all(code_snippets=snippets, out_paths=output_files)
    
    for index, extract_result in enumerate(extract_result_list):
        path_used = []
        for template in path_templates:
            if template:
                path = template.replace("index", str(index+1))
                path_used.append(path)
                os.makedirs(os.path.dirname(path), exist_ok=True)
            else:
                path_used.append(None)
        process_result = processor.process(extract_result, path_used[1])
        tree_result = builder.build(process_result, path_used[2], informal_statement_list[index], header_list[index], formal_statement_list[index])
        visualizer.visualize(tree_result, path_used[3]) if path_used[3] else None
        tree_result_list.append(tree_result)
    return tree_result_list


def tree_lean_codes(pool, header_list, formal_statement_list, informal_statement_list=None, save_folder_path="test_files", tag="test", extract_save=True, processed_save=True, opt_save=True, png_save=True):
    """
    Input header and formal statement to build the corresponding operator tree.
    """
    tree_result_list = build_opt(
        pool,
        header_list,
        formal_statement_list,
        informal_statement_list if informal_statement_list else [""] * len(header_list),
        extract_path=f"{save_folder_path}/{tag}/extract/code_index.jsonl" if extract_save else None,
        processed_path=f"{save_folder_path}/{tag}/processed/code_index.jsonl" if processed_save else None,
        opt_path=f"{save_folder_path}/{tag}/opt/code_index.json" if opt_save else None,
        png_path=f"{save_folder_path}/{tag}/figures/code_index.png" if png_save else None,
    )
    return tree_result_list


### ted-related functions
def ted_lean_codes(pool, label_header_list, label_formal_statement_list, predict_header_list, predict_formal_statement_list):
    """
    Input a pair of header and formal statements, build the corresponding operator tree and calculate the TED similarity.
    """
    label_tree_result_list = tree_lean_codes(pool, label_header_list, label_formal_statement_list, extract_save=False, processed_save=False, opt_save=False, png_save=False, tag="label")
    predict_tree_result_list = tree_lean_codes(pool, predict_header_list, predict_formal_statement_list, extract_save=False, processed_save=False, opt_save=False, png_save=False, tag="predict")

    ted_result_list = []
    for label_tree_result, predict_tree_result in zip(label_tree_result_list, predict_tree_result_list):
        result = OPTSimilarer().similarer(data_a=label_tree_result, data_b=predict_tree_result)
        ted_result_list.append(result)
    return ted_result_list


def ted_benchmark_codes(pool, benchmark, save_folder_path="experiment", data=None, acc_tag=True):
    """
    Input a benchmark and evaluate it using ted method.
    """
    if data is None:
        data = read_json(f"benchmark/{benchmark}.json")
    label_header_list, label_formal_statement_list = [], []
    predict_header_list, predict_formal_statement_list = [], []
    for item in data:
        for subitem in item["sub_questions"]:
            label_header_list.append(item["header"])
            label_formal_statement_list.append(item["FL (Label)"])
            predict_header_list.append(subitem["header"])
            predict_formal_statement_list.append(subitem["FL (Prediction)"])

    label_tree_result_list = tree_lean_codes(pool, label_header_list, label_formal_statement_list, save_folder_path=save_folder_path, tag=f"{benchmark}/ted_similarity/label")
    predict_tree_result_list = tree_lean_codes(pool, predict_header_list, predict_formal_statement_list, save_folder_path=save_folder_path, tag=f"{benchmark}/ted_similarity/predict")

    for index, (label_tree_result, predict_tree_result) in enumerate(zip(label_tree_result_list, predict_tree_result_list)):
        result = OPTSimilarer().similarer(data_a=label_tree_result, data_b=predict_tree_result)
        data[index]["sub_questions"][0][f"ted_similarity"] = result["ted_similarity"]
    write_json(f"{save_folder_path}/{benchmark}/ted_similarity/result.json", data)
    TEDSimilarity(benchmark, f"ted_similarity").ted_similarity() if acc_tag else None


def find_eq_children(tree_result):
    while isinstance(tree_result, dict):
        current_formal_content = tree_result.get("formal_content")
        if current_formal_content == "Eq <SLOT> <SLOT>" or current_formal_content == "<SLOT> = <SLOT>":
            return tree_result
        if current_formal_content == "<SLOT> → <SLOT>" or current_formal_content == "∀ (<SLOT> : <SLOT>), <SLOT>":
            if "children" in tree_result and tree_result["children"]:
                tree_result = tree_result["children"][-1]
                continue
        break
    return dict()


def ted_eq_children(pool, header_list, formal_statement_list):
    """
    After building the tree, take the subtrees on both sides of the equal sign =, calculate TED and return.
    """
    eq_children_list = []
    tree_result_list = tree_lean_codes(pool, header_list, formal_statement_list, tag="transted_similarity", extract_save=False, processed_save=False, opt_save=False, png_save=False)
    for item in tree_result_list:
        try:
            eq_children_list.append(find_eq_children(item["children"][-1]))
        except:
            eq_children_list.append({})

    ted_result_list = []
    for eq_children in eq_children_list:
        if eq_children != {}:
            result = OPTSimilarer().similarer(eq_children["children"][0], eq_children["children"][1])
        else: 
            result = {}
        ted_result_list.append(result)
    return ted_result_list


### lean-related functions
def lean4_scheduler(to_be_interaction_list):
    lean4_scheduler = FLVerifier()
    request_id_list = lean4_scheduler.submit_all_request(to_be_interaction_list)
    outputs_list = lean4_scheduler.get_all_request_outputs(request_id_list)
    lean4_scheduler.close()
    return outputs_list
    

def interact_with_lean(header_list, formal_statement_list, proofstep_list=None, print_tag=False):
    to_be_interaction_list = []
    if proofstep_list is not None:
        for header, formal_statement, proofstep in zip(header_list, formal_statement_list, proofstep_list):
            to_be_interaction_list.append(header + "\n" + formal_statement.replace("by sorry", "by") + "\n" + proofstep)
    else:
        for header, formal_statement in zip(header_list, formal_statement_list):
            if print_tag:
                to_be_interaction_list.append(header + "\n" + formal_statement + "\n#print " + formal_statement.split()[1])
            else:
                to_be_interaction_list.append(header + "\n" + formal_statement)
    return lean4_scheduler(to_be_interaction_list)


def get_lean_expression(header_list, formal_statement_list):
    outputs_list = interact_with_lean(header_list, formal_statement_list, print_tag=True)
    lean_expression_list = []
    pattern = re.compile(r":(.*):=\n", re.DOTALL)
    for index, item in enumerate(outputs_list):
        if item["pass"]:
            expression = pattern.search(item["infos"][-1]["data"]).group(1)
            expression = re.sub(r"\s+", " ", expression).strip()
            lean_expression_list.append(expression.strip())
        else:
            lean_expression_list.append("GET_LEAN_EXPRESSION_FAILED")
            print(f"Get Lean expression failed for query #{index}.\n")
    return lean_expression_list


def get_rw_suggestion(header_list, formal_statement_list):
    outputs_list = interact_with_lean(header_list, formal_statement_list, proofstep_list=["rw?"]*len(header_list))
    rw_suggestion_list = []
    for item in outputs_list:
        temp_suggestion_list = []
        if item["complete"] == True:
            temp_suggestion_list.append("No goals!")
        else:
            for proofstep in item.get("infos", []):
                try:
                    match = re.search(r"rw.*", proofstep["data"])
                    temp_suggestion_list.append(match.group(0))
                except:
                    continue
        rw_suggestion_list.append(temp_suggestion_list)
    return rw_suggestion_list


def get_updated_statement(header_list, formal_statement_list, proofstep_list):
    proofstep_list = [proofstep + "\nextract_goal" for proofstep in proofstep_list]
    outputs_list = interact_with_lean(header_list, formal_statement_list, proofstep_list=proofstep_list)

    for index, item in enumerate(outputs_list):
        if len(item) == 5 and 'raise JSONDecodeError("Expecting value", s, err.value) from None' in item["system_errors"]:
            formal_statement_list[index] = "No goals!" + proofstep_list[index].replace("\nextract_goal", "")
        else:
            try:
                assert len(item["errors"]) == 1 and item["errors"][0]["data"].startswith("unsolved goals") and item["errors"][0]["data"].count("case") <= 1
                expression = item["infos"][-1]["data"]
                pattern = r'extracted_1(\.{[^}]*})?'
                expression = re.sub(pattern, "extracted_1", expression)
                expression = re.sub(r"\s+", " ", expression).strip()
                expression = expression.replace("sorry", "by sorry").replace("_root_.extracted_1", "extracted_1")
                formal_statement_list[index] = expression
            except:
                formal_statement_list[index] = "Fail!"
    return formal_statement_list


### other functions
def merge_headers(a, b):
    imports, other_lines = set(), []
    def process_string(s):
        for line in s.splitlines():
            stripped_line = line.strip()
            if stripped_line.startswith("import "):
                imports.add(stripped_line)
            elif not stripped_line.startswith("open") and not stripped_line.startswith("variable"):
                other_lines.append(line)
    process_string(a)
    process_string(b)
    sorted_imports = sorted(list(imports))

    merged_other_lines = []
    last_line_was_empty = False
    for line in other_lines:
        if line.strip() == "":
            if not last_line_was_empty:
                merged_other_lines.append("")
                last_line_was_empty = True
        else:
            merged_other_lines.append(line)
            last_line_was_empty = False

    result_parts = []
    if sorted_imports:
        result_parts.append("\n".join(sorted_imports))
    if sorted_imports and any(line.strip() for line in merged_other_lines):
        result_parts.append("")
    if merged_other_lines:
        result_parts.append("\n".join(merged_other_lines).rstrip())
    return "\n".join(result_parts)


def get_interaction_data(results):
    temp_index_list, temp_header_list, temp_formal_statement_list = [], [], []
    for item in results:
        if item["indicator"]:
            temp_index_list.append(item["index"])
            temp_header_list.append(item["merged_header"])
            temp_formal_statement_list.append(item["init_eq"])
    return temp_index_list, temp_header_list, temp_formal_statement_list


def get_length_after_top_level_colon(text):
    nesting_level = 0
    open_brackets = "([{"
    close_brackets = ")]}"
    
    for index, char in enumerate(text):
        if char in open_brackets:
            nesting_level += 1
        elif char in close_brackets:
            if nesting_level > 0:
                nesting_level -= 1
        elif char == ':':
            if nesting_level == 0:
                return len(text[index + 1:])
    return len(text)


def run_and_time(name, num_queries, task_function):
    start_time = time.time()
    task_function()
    elapsed_time = time.time() - start_time
    avg_time = elapsed_time / num_queries
    print(f"{name} total time cost: {elapsed_time:.4f} seconds\n")
    print(f"{name} average time cost per query: {avg_time:.4f} seconds\n")
