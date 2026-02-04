import os
import time
import copy
import argparse
from pathlib import Path
from queue import PriorityQueue
from src.hover import ExtractorPool
from src.evaluator import TEDSimilarity
import utils


# TransTED configuration
ADDITIONAL_TACTIC_LIST = [
  "apply congrArg",
  "apply congrFun",
  "apply forall_congr; intro _",
  "apply implies_congr; all_goals (try rfl)",
  "ext",
  "rw [propext and_imp]",
  "norm_cast"
]
COMPLETE_PROOF_INFO = "No goals!"
FAILED_TACTIC_INFO = "Fail!"


# Lean configuration
NUM_SERVERS = 10
HOME_DIR = os.path.expanduser("~")
LEAN_PATH = f"{HOME_DIR}/.elan/bin/lean"
LEAN_WORKSPACE = f"{HOME_DIR}/dv_mathlib/4_9_0_rc1"


def search_node_to_dict(ted, eq, proofstep_list, number_of_rw_tactic, number_of_additional_tactic):
    return {
        "ted": ted,
        "eq": eq,
        "proofstep_list": proofstep_list,
        "number_of_rw_tactic": number_of_rw_tactic,
        "number_of_additional_tactic": number_of_additional_tactic
    }


def result_node_to_dict(index, vanilla_ted_similarity, merged_header, init_eq, indicator=True, successful_compilable=None, successful_exactq=None, successful_search=None, init_ted=None, init_larger_opt_size=None, final_ted=None):
    return {
        "index": index,
        "vanilla_ted_similarity": vanilla_ted_similarity,
        "merged_header": merged_header,
        "init_eq": init_eq,
        "indicator": indicator,  # if indicator==False, then the query is done
        "successful_compilable": successful_compilable,
        "successful_exact?": successful_exactq,
        "successful_search": successful_search,
        "init_ted": init_ted,
        "init_larger_opt_size": init_larger_opt_size,
        "final_ted": final_ted
    }


def evaluation_function(current_node):
    g_n = current_node["number_of_rw_tactic"] + current_node["number_of_additional_tactic"]
    h_n = current_node["ted"]
    return h_n


def prepare_data(pool, benchmark_file):
    queries = utils.read_json(benchmark_file)
    log.info(f"Number of total queries: {len(queries)}\n\n")

    header_label_list, header_prediction_list, fl_label_list, fl_prediction_list = [], [], [], []
    for query in queries:
        header_label_list.append(query["header"])
        header_prediction_list.append(query["sub_questions"][0]["header"])
        fl_label_list.append(query["FL (Label)"])
        fl_prediction_list.append(query["sub_questions"][0]["FL (Prediction)"])

    log.info("Vanilla TED of all pairs started.\n")
    if not os.path.exists(f"experiment/{benchmark}/transted_similarity/vanilla_ted_similarity.json"):
        vanilla_ted_similarity_list = utils.ted_lean_codes(pool, header_label_list, fl_label_list, header_prediction_list, fl_prediction_list)
        vanilla_ted_similarity_list = [vanilla_ted_similarity["ted_similarity"] for vanilla_ted_similarity in vanilla_ted_similarity_list]
        utils.write_json(f"experiment/{benchmark}/transted_similarity/vanilla_ted_similarity.json", vanilla_ted_similarity_list)
    else:
        vanilla_ted_similarity_list = utils.read_json(f"experiment/{benchmark}/transted_similarity/vanilla_ted_similarity.json")
    log.info("Vanilla TED of all pairs completed.\n\n")

    log.info("Lean expression of all init_eq started.\n")
    if not os.path.exists(f"experiment/{benchmark}/transted_similarity/init_eq.json"):
        lean_expression_list = utils.get_lean_expression(header_label_list+header_prediction_list, fl_label_list+fl_prediction_list)
        label_lean_expression_list, predict_lean_expression_list = lean_expression_list[:len(queries)], lean_expression_list[len(queries):]
        init_eq_list = [f"theorem extracted_1 : ({expr_1}) = ({expr_2}) := by sorry" for expr_1, expr_2 in zip(label_lean_expression_list, predict_lean_expression_list)]
        utils.write_json(f"experiment/{benchmark}/transted_similarity/init_eq.json", init_eq_list)
    else:
        init_eq_list = utils.read_json(f"experiment/{benchmark}/transted_similarity/init_eq.json")
    log.info("Lean expression of all init_eq completed.\n\n")

    log.info("Check all init_eq compilation started.\n")
    transted_results = []
    if not os.path.exists(f"experiment/{benchmark}/transted_similarity/check_init_eq_compilation.json"):
        merged_header_list = [utils.merge_headers(header_label, header_prediction) for header_label, header_prediction in zip(header_label_list, header_prediction_list)]
        outputs_list = utils.interact_with_lean(merged_header_list, init_eq_list)
        for index, item in enumerate(outputs_list):
            if item["pass"]:
                if "GET_LEAN_EXPRESSION_FAILED" in init_eq_list[index]:
                    log.info(f"Query #{index} compilation error due to Lean expression extraction failed previously.\n")
                    transted_results.append(result_node_to_dict(index, vanilla_ted_similarity_list[index], merged_header_list[index], init_eq_list[index], indicator=False, successful_compilable=False))
                else:
                    transted_results.append(result_node_to_dict(index, vanilla_ted_similarity_list[index], merged_header_list[index], init_eq_list[index], successful_compilable=True))
            else:
                log.info(f"Query #{index} compilation error due to equal sign direct connection.\n")    
                transted_results.append(result_node_to_dict(index, vanilla_ted_similarity_list[index], merged_header_list[index], init_eq_list[index], indicator=False, successful_compilable=False))
        utils.write_json(f"experiment/{benchmark}/transted_similarity/check_init_eq_compilation.json", transted_results)
    else:
        transted_results = utils.read_json(f"experiment/{benchmark}/transted_similarity/check_init_eq_compilation.json")
    log.info("Check all init_eq compilation completed.\n\n")
    return transted_results


def try_exactq(transted_results):
    log.info("Proof[exact?] of all init_eq started.\n")
    if not os.path.exists(f"experiment/{benchmark}/transted_similarity/proof_exact?.json"):
        temp_index_list, temp_header_list, temp_formal_statement_list = utils.get_interaction_data(transted_results)
        updated_formal_statement_list = utils.get_updated_statement(temp_header_list, copy.deepcopy(temp_formal_statement_list), ["exact?"]*len(temp_index_list))
        updated_results = [COMPLETE_PROOF_INFO in result for result in updated_formal_statement_list]
        for index, updated_result in enumerate(updated_results):
            if updated_result:
                log.info(f"Query #{temp_index_list[index]} can be proved by exact? directly.\n")
                transted_results[temp_index_list[index]]["indicator"] = False
                transted_results[temp_index_list[index]]["successful_exact?"] = True
            else:
                transted_results[temp_index_list[index]]["successful_exact?"] = False
                transted_results[temp_index_list[index]]["init_eq"] = temp_formal_statement_list[index]
        utils.write_json(f"experiment/{benchmark}/transted_similarity/proof_exact?.json", transted_results)    
    else:
        transted_results = utils.read_json(f"experiment/{benchmark}/transted_similarity/proof_exact?.json")
    log.info("Proof[exact?] of all init_eq completed.\n\n")
    return transted_results


def init_ted_eq(pool, transted_results):
    log.info("Calculation[init_ted] of all init_eq started.\n")
    if not os.path.exists(f"experiment/{benchmark}/transted_similarity/init_ted_eq.json"):
        temp_index_list, temp_header_list, temp_formal_statement_list = utils.get_interaction_data(transted_results)
        init_eq_related_ted_results = utils.ted_eq_children(pool, temp_header_list, temp_formal_statement_list)
        for index, init_eq_related_ted_result in enumerate(init_eq_related_ted_results):
            if init_eq_related_ted_result.get("ted") == None: 
                transted_results[temp_index_list[index]]["indicator"] = False
                transted_results[temp_index_list[index]]["successful_compilable"] = False
                transted_results[temp_index_list[index]]["init_ted"] = 10000  # outliers
                log.info(f"Query #{temp_index_list[index]} ted_eq_children failed {temp_formal_statement_list[index]}\n")
            else:
                transted_results[temp_index_list[index]]["init_ted"] = init_eq_related_ted_result["ted"]
                transted_results[temp_index_list[index]]["init_larger_opt_size"] = max(init_eq_related_ted_result["size_a"], init_eq_related_ted_result["size_b"])  # 分别对应左右子树的size，并取最大值
        utils.write_json(f"experiment/{benchmark}/transted_similarity/init_ted_eq.json", transted_results)
    else:
        transted_results = utils.read_json(f"experiment/{benchmark}/transted_similarity/init_ted_eq.json")
    log.info("Calculation[init_ted] of all init_eq completed.\n\n")
    return transted_results


def load_last_log(transted_results):
    log.info("Update last log result started.\n")
    if os.path.exists(f"experiment/{benchmark}/transted_similarity/last_record.log"):
        last_log_results = utils.parse_query_log(f"experiment/{benchmark}/transted_similarity/last_record.log")
        for item in last_log_results:
            transted_results[item["index"]]["indicator"] = False
            transted_results[item["index"]]["successful_search"] = item["successful_search"]
            transted_results[item["index"]]["final_ted"] = item["final_ted"]
        utils.write_json(f"experiment/{benchmark}/transted_similarity/update_last_log_result.json", transted_results)
    log.info("Update last log result completed.\n\n")
    return transted_results


def expand_current_node(pool, current_node, header_merged, unique_eq):
    rw_tactic_list = utils.get_rw_suggestion([header_merged], [current_node["eq"]])[0]
    if COMPLETE_PROOF_INFO in rw_tactic_list:
        final_node = search_node_to_dict(
            ted=0,
            eq=current_node["eq"],
            proofstep_list=current_node["proofstep_list"] + ["rw?"],
            number_of_rw_tactic=current_node["number_of_rw_tactic"] + 1,
            number_of_additional_tactic=current_node["number_of_additional_tactic"]
        )
        return [], unique_eq, final_node, ["rw?"]

    total_tactic_list = ADDITIONAL_TACTIC_LIST + rw_tactic_list[:5]
    results = utils.get_updated_statement([header_merged]*len(total_tactic_list), [current_node["eq"]]*len(total_tactic_list), total_tactic_list)
    success_tactic_list, success_updated_statement = [], []
    for index, result in enumerate(results):
        if COMPLETE_PROOF_INFO in result:
            tactic = result.replace(COMPLETE_PROOF_INFO, "")
            final_node = search_node_to_dict(
                ted=0,
                eq=current_node["eq"],
                proofstep_list=current_node["proofstep_list"] + [tactic],
                number_of_rw_tactic=current_node["number_of_rw_tactic"] + (1 if tactic in rw_tactic_list else 0),
                number_of_additional_tactic=current_node["number_of_additional_tactic"] + (1 if tactic in ADDITIONAL_TACTIC_LIST else 0)
            )
            return [], unique_eq, final_node, [tactic]
        elif result == FAILED_TACTIC_INFO:
            continue
        else:
            success_tactic_list.append(total_tactic_list[index])
            success_updated_statement.append(result)
    log.info(f"Number of nodes successfully expanded: {len(success_tactic_list)} out of {len(total_tactic_list)}\n")

    new_node_list = []
    expand_proofstep_list = []
    if success_updated_statement != []:
        new_node_ted_results = utils.ted_eq_children(pool, [header_merged]*len(success_updated_statement), success_updated_statement)
        for index, new_node_ted_result in enumerate(new_node_ted_results):
            if new_node_ted_result == 0:
                log.warning(f"TED result is 0 for {success_updated_statement[index]}, treating as proved.")
                final_node = search_node_to_dict(
                    ted=0,
                    eq=success_updated_statement[index],
                    proofstep_list=current_node["proofstep_list"] + [success_tactic_list[index]],
                    number_of_rw_tactic=current_node["number_of_rw_tactic"] + (1 if success_tactic_list[index] in rw_tactic_list else 0),
                    number_of_additional_tactic=current_node["number_of_additional_tactic"] + (1 if success_tactic_list[index] in ADDITIONAL_TACTIC_LIST else 0)
                )
                return [], unique_eq, final_node, [success_tactic_list[index]]
            if new_node_ted_result.get("ted") == None:
                log.info(f"ted_eq_children failed (hence discarded) for the expanded statement {success_updated_statement[index]}\n")
            elif success_updated_statement[index] not in unique_eq:
                unique_eq.add(success_updated_statement[index])
                new_node = search_node_to_dict(
                    ted=new_node_ted_result["ted"],
                    eq=success_updated_statement[index],
                    proofstep_list=current_node["proofstep_list"] + [success_tactic_list[index]],
                    number_of_rw_tactic=current_node["number_of_rw_tactic"] + (1 if success_tactic_list[index] in rw_tactic_list else 0),
                    number_of_additional_tactic=current_node["number_of_additional_tactic"] + (1 if success_tactic_list[index] in ADDITIONAL_TACTIC_LIST else 0)
                )
                new_node_list.append(new_node)
                expand_proofstep_list.append(success_tactic_list[index])
    return new_node_list, unique_eq, None, expand_proofstep_list


def try_search(pool, transted_results, search_tree_size):
    log.info("TransTED search started.\n")
    if not os.path.exists(f"experiment/{benchmark}/transted_similarity/intermediate_result.json"):
        TIMEOUT_SECONDS = 600
        temp_index_list, temp_header_list, temp_formal_statement_list = utils.get_interaction_data(transted_results)
        for index, header_merged, init_eq in zip(temp_index_list, temp_header_list, temp_formal_statement_list):
            # preparation
            unique_eq = set([init_eq])  # 使用set存储已经搜索过的节点
            priority_queue = PriorityQueue()
            number_count = 1  # 用于区分优先队列中cost相同的节点，保证先进先出，同时是tree size的计数器
            search_node_count = 0  # 记录搜索过的节点数
            root_node = search_node_to_dict(
                ted=transted_results[index]["init_ted"],
                eq=init_eq,
                proofstep_list=[],
                number_of_rw_tactic=0,
                number_of_additional_tactic=0
            )
            min_ted_node = root_node
            priority_queue.put((evaluation_function(root_node), utils.get_length_after_top_level_colon(root_node["eq"]), number_count, root_node))

            # expansion
            log.info(f"====================Query #{index} started.====================\n")
            start_time = time.time()
            final_node = None
            while priority_queue.qsize() > 0 and number_count <= search_tree_size and time.time() - start_time <= TIMEOUT_SECONDS:
                cost, _, _, current_node = priority_queue.get()
                search_node_count += 1
                if cost < evaluation_function(min_ted_node):
                    min_ted_node = current_node
                if 1 - min_ted_node["ted"]/transted_results[index]["init_larger_opt_size"] > 0.8:
                    log.info(f"Early stopping as ted similarity reached 0.8 threshold.\n")
                    break

                log.info(f"Try to rw? & additional tactic for the current node:\n"
                    f"#cost: {cost}\n"
                    f"#ted: {current_node['ted']}\n"
                    f"#eq: {current_node['eq']}\n"
                    f"#proofstep_list: {current_node['proofstep_list']}\n"
                    f"#number_of_rw_tactic: {current_node['number_of_rw_tactic']}\n"
                    f"#number_of_additional_tactic: {current_node['number_of_additional_tactic']}\n"
                )
                new_node_list, unique_eq, final_node, expand_proofstep_list = expand_current_node(pool, current_node, header_merged, unique_eq)

                if final_node is not None:
                    transted_results[index]["indicator"] = False
                    transted_results[index]["successful_search"] = True
                    log.info(f"Query #{index} can be proved by {final_node['proofstep_list']} directly.\n")
                    min_ted_node = final_node
                    log.info(f"[real-time] This expanded proofstep list: {expand_proofstep_list}\n")
                    log.info(f"[real-time] Number of searched nodes: {search_node_count}\n")
                    log.info(f"[real-time] Size of priority queue: {priority_queue.qsize()}\n")
                    log.info(f"[real-time] Size of search tree: {number_count}/{search_tree_size}\n")
                    break
                else:
                    log.info(f"New node added to the priority queue:\n")
                    for new_node in new_node_list:
                        number_count += 1
                        priority_queue.put((evaluation_function(new_node), utils.get_length_after_top_level_colon(new_node["eq"]), number_count, new_node))
                        log.info(f"{new_node}\n")
                    log.info(f"[real-time] This expanded proofstep list: {expand_proofstep_list}\n")
                    log.info(f"[real-time] Number of searched nodes: {search_node_count}\n")
                    log.info(f"[real-time] Size of priority queue: {priority_queue.qsize()}\n")
                    log.info(f"[real-time] Size of search tree: {number_count}/{search_tree_size}\n")

            # finalization
            log.info(f"Search ended.\n")
            log.info(f"Time cost for searching: {time.time()-start_time} seconds\n")
            
            if final_node is None:
                if transted_results[index].get("successful_search") is None:
                    transted_results[index]["successful_search"] = False
                log.warning(f"Query #{index} search failed (reached threshold, tree size limit or timeout).\n")

            if time.time() - start_time > TIMEOUT_SECONDS:
                log.info(f"Skipping queue finalization due to timeout.\n")
            else:
                log.info(f"There are {priority_queue.qsize()} elements remaining in the priority queue:\n")
                while priority_queue.qsize() > 0:
                    cost, _, _, current_node = priority_queue.get()
                    log.info(f"{current_node}\n")
                    if cost < evaluation_function(min_ted_node):
                        min_ted_node = current_node

            transted_results[index]["final_ted"] = min_ted_node.get("ted", None)
            log.info(f"Final choosed node with minimum cost:\n"
                f"#cost: {evaluation_function(min_ted_node)}\n"
                f"#ted: {min_ted_node['ted']}\n"
                f"#eq: {min_ted_node['eq']}\n"
                f"#proofstep_list: {min_ted_node['proofstep_list']}\n"
                f"#number_of_rw_tactic: {min_ted_node['number_of_rw_tactic']}\n"
                f"#number_of_additional_tactic: {min_ted_node['number_of_additional_tactic']}\n"
            )
            log.info(f"====================Query #{index} ended.====================\n\n")
    else:
        transted_results = utils.read_json(f"experiment/{benchmark}/transted_similarity/intermediate_result.json")
    return transted_results


def main(benchmark, search_tree_size):
    with ExtractorPool(num_workers=NUM_SERVERS, lean_bin=LEAN_PATH, mathlib_path=LEAN_WORKSPACE) as pool:    
        benchmark_file = f"benchmark/{benchmark}.json"
        transted_results = prepare_data(pool, benchmark_file)
        transted_results = try_exactq(transted_results)
        transted_results = init_ted_eq(pool, transted_results)
        transted_results = load_last_log(transted_results)
        transted_results = try_search(pool, transted_results, search_tree_size)
    utils.write_json(f"experiment/{benchmark}/transted_similarity/intermediate_result.json", transted_results)
    
    data = utils.read_json(benchmark_file)
    for transted_result, item in zip(transted_results, data):
        if transted_result["successful_compilable"] == False:
            item["sub_questions"][0]["type"] = "compile error, use the vanilla ted similarity"
            item["sub_questions"][0]["transted_similarity"] = transted_result["vanilla_ted_similarity"]
        elif transted_result["successful_exact?"] == True:
            item["sub_questions"][0]["type"] = "exact? provable"
            item["sub_questions"][0]["transted_similarity"] = 1.0
        elif transted_result["successful_search"] == True:
            item["sub_questions"][0]["type"] = "search provable"
            item["sub_questions"][0]["transted_similarity"] = 1.0
        else:
            item["sub_questions"][0]["type"] = "search failed, use the searched min ted similarity"
            item["sub_questions"][0]["transted_similarity"] = 1-transted_result["final_ted"]/transted_result["init_larger_opt_size"]
    utils.write_json(f"experiment/{benchmark}/transted_similarity/result.json", data)
    TEDSimilarity(benchmark, "transted_similarity").ted_similarity()


if __name__ == "__main__":
    # Argument parser
    parser = argparse.ArgumentParser()
    parser.add_argument("--benchmark", type=str, default="EPLA-miniF2F", help="the benchmark to be evaluated, i.e. EPLA-miniF2F or EPLA-ProofNet")
    parser.add_argument("--search_tree_size", type=int, default=32, help="the max size of the search tree")
    benchmark = parser.parse_args().benchmark
    search_tree_size = parser.parse_args().search_tree_size

    # Log configuration
    log_file = Path(f"experiment/{benchmark}/transted_similarity/record.log")
    log = utils.create_log(log_file)

    # main function
    transted_time = time.time()
    main(benchmark, search_tree_size)
    elapsed_time = time.time() - transted_time
    avg_time = elapsed_time / len(utils.read_json(f"benchmark/{benchmark}.json"))
    print(f"transted_similarity total time cost: {elapsed_time:.4f} seconds\n")
    print(f"transted_similarity average time cost per query: {avg_time:.4f} seconds\n")
    