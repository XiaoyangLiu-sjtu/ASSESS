import os
import re
import copy
from nltk.translate.bleu_score import sentence_bleu, SmoothingFunction
from src.verifier import FLVerifier
import src.utilser as utilser


class Evaluator:
    def __init__(self, benchmark, metric_name):
        self.benchmark = benchmark
        self.metric_name = metric_name
        self.dataset_path = f"benchmark/{benchmark}.json"
        self.data = utilser.read_json(self.dataset_path)
        self.result_path = f"experiment/{benchmark}/{metric_name}/result.json"
        self.acc_path = f"experiment/{benchmark}/{metric_name}/accuracy.json"

    def summary(self, data):
        stats = {
            "true_positive": 0, "true_negative": 0,
            "false_positive": 0, "false_negative": 0,
            "total": 0
        }
        for item in data:
            human_eval = "same" if item["sub_questions"][0]["provability"] else "different"
            if item["sub_questions"][0][self.metric_name] == human_eval:
                if human_eval == "same":
                    stats["true_positive"] += 1
                else:
                    stats["true_negative"] += 1
            else:
                if human_eval == "same":
                    stats["false_negative"] += 1
                else:
                    stats["false_positive"] += 1
            stats["total"] += 1
        return {self.metric_name: self.calculate_metrics(stats)}

    def calculate_metrics(self, stats):
        def _safe_divide(numerator, denominator):
            return numerator / denominator if denominator != 0 else 0.0

        tp = stats.get("true_positive", 0)
        fp = stats.get("false_positive", 0)
        tn = stats.get("true_negative", 0)
        fn = stats.get("false_negative", 0)
        total = stats.get("total", 0)

        precision = _safe_divide(tp, tp + fp)
        recall = _safe_divide(tp, tp + fn)
        accuracy = _safe_divide(tp + tn, total)
    
        observed_agreement = accuracy
        actual_pos = tp + fn
        actual_neg = tn + fp
        predicted_pos = tp + fp
        predicted_neg = tn + fn   
        chance_agreement = _safe_divide((actual_pos * predicted_pos) + (actual_neg * predicted_neg), total**2)
        kappa = _safe_divide(observed_agreement - chance_agreement, 1 - chance_agreement)

        stats.update({
            "precision": precision,
            "recall": recall,
            "accuracy": accuracy,
            "kappa": kappa,
        })
        return stats

    def traversal_threshold(self, threshold, ted_data=None):
        if ted_data:
            data = copy.deepcopy(ted_data)
        else:
            data = copy.deepcopy(self.data)

        for item in data:
            item["sub_questions"][0][self.metric_name] = "same" if item["sub_questions"][0][self.metric_name] >= threshold else "different"
        result = self.summary(data)
        result["threshold"] = threshold
        return result
    
    def best_result_threshold(self, results):
        best_result = max(results,
            key=lambda item: (
                item.get(self.metric_name, {}).get("kappa", -float("inf")),
                item.get(self.metric_name, {}).get("accuracy", -float("inf")),
                item.get(self.metric_name, {}).get("precision", -float("inf")),
                item.get(self.metric_name, {}).get("recall", -float("inf"))
            ))
        return best_result
    
    def write_results(self):
        self.data = utilser.read_json(f"/nfs/my/lxy/ASSESS/experiment/EPLA-ProofNet/{self.metric_name}/result.json")
        metric_result = self.summary(self.data)
        # utilser.write_json(self.result_path, self.data)
        utilser.write_json(self.acc_path, metric_result)


class IdentityMatch(Evaluator):
    def __init__(self, benchmark, metric_name="identity_match"):
        super().__init__(benchmark, metric_name)

    def identity_match(self):
        for item in self.data:
            label = re.sub(r"\s", "", item["FL (Label)"]).strip().replace(item["name"], "")
            predict = re.sub(r"\s", "", item["sub_questions"][0]["FL (Prediction)"]).strip().replace(item["sub_questions"][0]["name"], "")
            item["sub_questions"][0][self.metric_name] = "same" if label == predict else "different"
        self.write_results()


class Typecheck(Evaluator):
    def __init__(self, benchmark, metric_name="typecheck"):
        super().__init__(benchmark, metric_name)

    def typecheck(self):
        for item in self.data:
            item["sub_questions"][0][self.metric_name] = "same"
        self.write_results()


class BLEU(Evaluator):
    def __init__(self, benchmark, metric_name="bleu"):
        super().__init__(benchmark, metric_name)

    def bleu(self):
        for item in self.data:
            item["sub_questions"][0][self.metric_name] = sentence_bleu(
                [item["FL (Label)"].replace(item["name"], "").split()],
                item["sub_questions"][0]["FL (Prediction)"].replace(item["sub_questions"][0]["name"], "").split(),
                smoothing_function=SmoothingFunction().method4)
        results = [self.traversal_threshold(i * 0.001) for i in range(0, 1001)]
        best_result = self.best_result_threshold(results)
        utilser.write_json(self.result_path, self.data)
        utilser.write_json(self.acc_path, [best_result] + results)



MAJORITY_VOTING_PROMPT_TEMPLATE = """Please check following two math problems is same or different? Please consider each statement in two problems, they are different if any statement is different. Please point out any differences you found. Please reply **same** or **different** in the final sentence with bold format.

Problem 1: {THM_1}

Problem 2: {THM_2}
"""
class MajorityVoting(Evaluator):
    def __init__(self, benchmark, metric_name="majority_voting"):
        super().__init__(benchmark, metric_name)

    def evaluate(self, model, index):
        task_list = [
            {
                "informal_statement": item["NL"],
                "back_translation": item["sub_questions"][0]["back_translation"]
            }
            for item in self.data
        ]
        responses = model.generate_batch(task_list)

        results = []
        for task, result, output in responses:
            results.append({"informal_statement": task["informal_statement"],
                            "back_translation": task["back_translation"],
                            "response": result,
                            "vote": output})
        file_path = self.result_path.replace("result.json", f"vote_{index}.json")
        utilser.write_json(file_path, results)

    def merge_json_files(self, file_paths, output_path):
        all_data = [utilser.read_json(path) for path in file_paths]
        min_len = min(len(data) for data in all_data)
        merged_list = []
        for idx in range(min_len):
            for data in all_data:
                merged_list.append(data[idx])
        utilser.write_json(output_path, merged_list)

    def aggregate_data(self):
        self.merge_json_files([f"experiment/{self.benchmark}/{self.metric_name}/vote_{i}.json" for i in range(1, 17)], f"experiment/{self.benchmark}/{self.metric_name}/majority_voting.json")
        majority_voting_data = utilser.read_json(f"experiment/{self.benchmark}/{self.metric_name}/majority_voting.json")
        total_groups, current_group = 0, []
        for item in majority_voting_data:
            current_group.append(item)
            if len(current_group) == 16:
                vote_counts = {"same": 0, "different": 0}
                for subitem in current_group:
                    vote_counts[subitem["vote"]] += 1
                majority_voting = "same" if vote_counts["same"] > vote_counts["different"] else "different"
                self.data[total_groups]["sub_questions"][0]["majority_voting"] = majority_voting
                current_group = []
                total_groups += 1
        self.write_results()
        
    def majority_voting(self):
        DeepSeekModel = utilser.DeepSeek(prompt=MAJORITY_VOTING_PROMPT_TEMPLATE)
        for i in range(1, 17):
            self.evaluate(DeepSeekModel, i)
            print(f"Majority Voting round {i} done.")
        self.aggregate_data()
        

class DefinitionalEquality(Evaluator):
    def __init__(self, benchmark, metric="definitional_equality"):
        super().__init__(benchmark, metric)

    def merge_headers(self, a, b):
        imports = set()
        other_lines = []

        def process_string(s: str):
            for line in s.splitlines():
                stripped_line = line.strip()
                if stripped_line.startswith("import "):
                    imports.add(stripped_line)
                else:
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
    
    def verify_statement(self, formal_statements_list):
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        lean4_scheduler = FLVerifier()
        request_id_list = lean4_scheduler.submit_all_request(formal_statements_list)
        outputs_list = lean4_scheduler.get_all_request_outputs(request_id_list)
        lean4_scheduler.close()
        return outputs_list
    
    def definitional_equality(self):
        formal_statements_list = []
        for item in self.data:
            header = self.merge_headers(item["header"], item["sub_questions"][0]["header"])
            label_statement = item["FL (Label)"].replace(item["name"], "thm_P")
            predict_statement = item["sub_questions"][0]["FL (Prediction)"].replace(item["sub_questions"][0]["name"], "thm_Q")
            formal_statement = "example : thm_P = thm_Q := by rfl"
            formal_statements_list.append(header + "\n\n" + label_statement + "\n\n" + predict_statement + "\n\n" + formal_statement)

        outputs_list = self.verify_statement(formal_statements_list)
        for index, outputs in enumerate(outputs_list):
            if outputs.get("pass") is True:
                self.data[index]["sub_questions"][0][self.metric_name] = "same"
            else:
                self.data[index]["sub_questions"][0][self.metric_name] = "different"
        self.write_results()


CODEBLOCK_PATTERN = re.compile(r"```(?:.*?)\n(.*?)```", flags=re.DOTALL)
BANNED_TOKENS = ['sorry', 'admit', 'by_contra']
ALLOWED_TACTICS = [
    'apply',
    'by_contra',
    'cases\'',
    'constructor',
    'exact',
    'exact?',
    'ext',
    'have',
    'intro',
    'intros',
    'rw',
    'use'
]
EQUIV_PROVING_PROMPT_TEMPLATE = """[UNUSED_TOKEN_146]user\nGiven two Lean 4 theorems, please prove `thm_Q` with `thm_P`.
You can only use the following tactics: {ALLOWED_TACTICS}
`thm_P` should be used at least once in the proof.
DO NOT add any extra explanation.
Here are some examples:

Input:
```
import Mathlib

open Topology Filter Real Complex TopologicalSpace Finset
open scoped BigOperators
noncomputable section


theorem thm_P : ¬ ∃ (x : ℚ), ( x ^ 2 = 12 ) := by sorry

theorem thm_Q (q : ℚ ) :q ^ 2 ≠ 12 := by
```
Output:
```
exact (not_exists.mp thm_P) q
```

---

Input:
```
import Mathlib

open Fintype Subgroup Set Polynomial Ideal
open scoped BigOperators
noncomputable section


theorem thm_P {p q r : ℕ} {G : Type*} [Group G]
  [Fintype G]  (hpqr : p < q ∧ q < r)
  (hpqr1 : p.Prime ∧ q.Prime ∧ r.Prime)(hG : card G = p*q*r) :
  Nonempty (Sylow p G) ∨ Nonempty (Sylow q G) ∨ Nonempty (Sylow r G) := by sorry

theorem thm_Q {p : ℕ } {q : ℕ } {r : ℕ } {G : Type u_1} [Group G] [Fintype G] (hp : Nat.Prime p) (hq : Nat.Prime q) (hr : Nat.Prime r) (hpq : p < q) (hqr : q < r) (hG : Fintype.card G = p * q * r) :Nonempty (Sylow p G) ∨ Nonempty (Sylow q G) ∨ Nonempty (Sylow r G) := by
```
Output:
```
exact thm_P (And.intro hpq hqr) (And.intro hp (And.intro hq hr)) hG
```

---

Input:
```
import Mathlib

open Fintype Complex Polynomial LinearMap FiniteDimensional Module Module.End
open scoped BigOperators


theorem thm_P {F V : Type*} [AddCommGroup V] [Field F]
  [Module F V] (S T : End F V) :
  (S * T).Eigenvalues = (T * S).Eigenvalues := by sorry

theorem thm_Q {K : Type v} {V : Type w} [Field K] [AddCommGroup V] [Module K V] (S : Module.End K V) (T : Module.End K V) :Module.End.Eigenvalues (S * T) = Module.End.Eigenvalues (T * S) := by
```
Output:
```
exact @thm_P K V _ _ _ S T
```

---

Input:
```
import Mathlib

open Function Fintype Subgroup Ideal Polynomial Submodule Zsqrtd
open scoped BigOperators
noncomputable section


theorem thm_P
    {p : ℕ} {hp : Nat.Prime p} (h : ∃ r : ℕ, p = 2 ^ r + 1) :
    ∃ (k : ℕ), p = 2 ^ (2 ^ k) + 1 := by sorry

theorem thm_Q {p : ℕ } (hp : Nat.Prime p) (h : ∃ (r : ℕ ), p = 2 ^ r + 1) :∃ (k : ℕ ), p = 2 ^ 2 ^ k + 1 := by
```
Output:
```
exact @thm_P p hp h
```

---

Input:
```
import Mathlib

open Fintype Set Real Ideal Polynomial
open scoped BigOperators
noncomputable section


theorem thm_P {G : Type*} [Group G]
  [Fintype G] (hG2 : Even (card G)) :
  ∃ (a : G), a ≠ 1 ∧ a = a⁻¹ := by sorry

theorem thm_Q {G : Type*} [Group G] [Fintype G] (h : Fintype.card G % 2 = 0) :
    ∃ a : G, a ≠ 1 ∧ a = a⁻¹ := by
```
Output:
```
have hG : Even (card G) := by exact?
exact thm_P hG
```

---

According to the task description and examples, given the following two Lean 4 theorems, please prove `thm_Q` with `thm_P`.

Input:
```
{autoformalization_result}
```
Output:
[UNUSED_TOKEN_145]\n[UNUSED_TOKEN_146]assistant\n
""".replace('{ALLOWED_TACTICS}', '[' + ', '.join(ALLOWED_TACTICS) + ']')
class BEq(DefinitionalEquality):
    def __init__(self, benchmark, metric="beq"):
        super().__init__(benchmark, metric)

    def prepare_data(self, direction, proof_content):
        formal_statements_list = []
        data = copy.deepcopy(self.data)
        for item in data:
            for subitem in item["sub_questions"]:
                header = self.merge_headers(item["header"], subitem["header"])
                if direction == "label4prediction":
                    label_statement = item["FL (Label)"].replace(item["name"], "thm_P")
                    predict_statement = subitem["FL (Prediction)"].replace(subitem["name"], "thm_Q").replace(":= by sorry", proof_content)
                    formal_statements_list.append(header + "\n\n" + label_statement + "\n\n" + predict_statement)
                elif direction == "prediction4label":
                    predict_statement = subitem["FL (Prediction)"].replace(subitem["name"], "thm_P")
                    label_statement = item["FL (Label)"].replace(item["name"], "thm_Q").replace(":= by sorry", proof_content)
                    formal_statements_list.append(header + "\n\n" + predict_statement + "\n\n" + label_statement)
        return formal_statements_list
    
    def process_data(self, tag, direction, outputs_list, responses_list=None):
        data = copy.deepcopy(self.data)
        for index, outputs in enumerate(outputs_list):
            if outputs.get("errors") == [] and outputs.get("pass") is True:
                if tag.startswith("llm") and "thm_P" in responses_list[index]:
                    data[index]["sub_questions"][0][f"{tag}_{direction}"] = True
                    data[index]["sub_questions"][0][f"{tag}_{direction} | verified_code"] = outputs.get("verified_code")
                    data[index]["sub_questions"][0][f"{tag}_{direction} | proof_content"] = responses_list[index]
                else:
                    infos = outputs.get("infos", "")
                    for info in infos:
                        info_data = info.get("data", "")
                        if "Try this: exact" in info_data and "thm_P" in info_data:
                            data[index]["sub_questions"][0][f"{tag}_{direction}"] = True
                            data[index]["sub_questions"][0][f"{tag}_{direction} | verified_code"] = outputs.get("verified_code")
                            data[index]["sub_questions"][0][f"{tag}_{direction} | proof_content"] = responses_list[index] if responses_list else "exact?"
                            break
        return data

    def write_data(self, tag, model=None):
        data_list = []
        for direction in ["label4prediction", "prediction4label"]:
            if tag == "heuristic":
                formal_statements_list = self.prepare_data(direction, ":= by exact?")
            else:
                formal_statements_list = self.prepare_data(direction, ":= by \n")
                responses_list = model.generate_batch(formal_statements_list)
                responses_json = []
                for idx, response in enumerate(responses_list):
                    formal_statements_list[idx] = formal_statements_list[idx]+response[0].strip()
                    responses_json.append(response[0].strip())
                utilser.write_json(f"experiment/{self.benchmark}/{self.metric_name}/{tag}_{direction}_responses.json", responses_json)
            utilser.write_json(f"experiment/{self.benchmark}/{self.metric_name}/{tag}_{direction}.json", formal_statements_list)

            formal_statements_list = utilser.read_json(f"experiment/{self.benchmark}/{self.metric_name}/{tag}_{direction}.json")
            responses_list = utilser.read_json(f"experiment/{self.benchmark}/{self.metric_name}/{tag}_{direction}_responses.json") if tag != "heuristic" else None
            outputs_list = self.verify_statement(formal_statements_list)
            process_data = self.process_data(tag, direction, outputs_list, responses_list if tag != "heuristic" else None)
            data_list.append(process_data)
            print(f"Processed {tag} {direction} done.")

        for item, item1, item2 in zip(self.data, data_list[0], data_list[1]):
            if item1["sub_questions"][0].get(f"{tag}_label4prediction"):
                item["sub_questions"][0][f"{tag}_label4prediction"] = True
                item["sub_questions"][0][f"{tag}_label4prediction | verified_code"] = item1["sub_questions"][0][f"{tag}_label4prediction | verified_code"]
                item["sub_questions"][0][f"{tag}_label4prediction | proof_content"] = item1["sub_questions"][0][f"{tag}_label4prediction | proof_content"]
            if item2["sub_questions"][0].get(f"{tag}_prediction4label"):
                item["sub_questions"][0][f"{tag}_prediction4label"] = True
                item["sub_questions"][0][f"{tag}_prediction4label | verified_code"] = item2["sub_questions"][0][f"{tag}_prediction4label | verified_code"]
                item["sub_questions"][0][f"{tag}_prediction4label | proof_content"] = item2["sub_questions"][0][f"{tag}_prediction4label | proof_content"]
        utilser.write_json(f"experiment/{self.benchmark}/{self.metric_name}/{tag}.json", self.data)

    def beq(self):
        self.write_data("heuristic")
        InternLM2MathPlus20B = utilser.InternLM2MathPlus(prompt=EQUIV_PROVING_PROMPT_TEMPLATE, codeblock_pattern=CODEBLOCK_PATTERN, banned_tokens=BANNED_TOKENS, allowed_tactics=ALLOWED_TACTICS)
        for i in range(1, 17):
            self.write_data(f"llm_{i}", InternLM2MathPlus20B)
        
        for item in self.data:
            if item["sub_questions"][0].get("heuristic_label4prediction") and item["sub_questions"][0].get("heuristic_prediction4label"):
                item["sub_questions"][0]["beq"] = "same"
            elif any(item["sub_questions"][0].get(f"llm_{i}_label4prediction") for i in range(1, 17)) and any(item["sub_questions"][0].get(f"llm_{i}_prediction4label") for i in range(1, 17)):
                item["sub_questions"][0]["beq"] = "same"
            else:
                item["sub_questions"][0]["beq"] = "different"
        self.write_results()


class TEDSimilarity(Evaluator):
    def __init__(self, benchmark, metric_name="ted_similarity"):
        super().__init__(benchmark, metric_name)

    def ted_similarity(self):
        ted_data = utilser.read_json(self.result_path)
        results = [self.traversal_threshold(i * 0.001, ted_data) for i in range(0, 1001)]
        best_result = self.best_result_threshold(results)
        utilser.write_json(self.acc_path, [best_result] + results)
        