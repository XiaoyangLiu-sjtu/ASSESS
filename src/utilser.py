import os
import re
import json
from tqdm import tqdm
from openai import OpenAI
from vllm import LLM, SamplingParams
from transformers import AutoTokenizer
from concurrent.futures import ThreadPoolExecutor


### file-related functions
def read_json(file_path):
    with open(file_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data


def write_json(file_path, data):
    os.makedirs(os.path.dirname(file_path), exist_ok=True)
    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)


### LLM-related functions
class DeepSeek:
    def __init__(self, prompt):
        self.name_or_path = "deepseek-chat"
        self.base_url = "https://api.deepseek.com"
        self.api_key = "sk-xxx"
        self.sampling_params = {
            "temperature": 0.7
        }
        self.prompt = prompt
        self.client = self._init_model()

    def _init_model(self):
        return OpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=10000,
            max_retries=10,
        )

    def get_query(self, task):
        query = self.prompt.format(
            THM_1 = task["informal_statement"],
            THM_2 = task["back_translation"]
        )
        return [
            {"role": "system", "content": "You are an expert on Lean 4 and Isabelle."},
            {"role": "user", "content": query}
        ]

    def generate(self, task):
        try:
            response = self.client.chat.completions.create(
                model=self.name_or_path,
                messages=self.get_query(task),
                **self.sampling_params,
            )
            return response.choices[0].message.content
        except:
            return "null"
        
    def generate_batch(self, task_list, desc="NLI Check", max_workers=20):
        responses = []
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(self.generate, task): task for task in task_list}
            for future in tqdm(futures, total=len(task_list), desc=desc):
                task = futures[future]
                result = future.result()
                if "**same**" in result:
                    responses.append((task, result, "same"))
                elif "**different**" in result:
                    responses.append((task, result, "different"))
                else:
                    responses.append((task, result, "null"))
        return responses


class InternLM2MathPlus:
    def __init__(self, prompt, codeblock_pattern=None, banned_tokens=None, allowed_tactics=None):
        self.name_or_path = "../Models/internlm2-math-plus-20b"
        self.gpus = 1
        self.sampling_params = {
            "max_tokens": 512,
            "temperature": 0.7,
            "stop": ["[UNUSED_TOKEN_146]", "[UNUSED_TOKEN_145]", "<|im_end|>"]
        }
        self.prompt = prompt
        self.codeblock_pattern = codeblock_pattern
        self.banned_tokens = banned_tokens
        self.allowed_tactics = allowed_tactics
        self._init_model()

    def _init_model(self):
        self.model = LLM(
            model=self.name_or_path,
            tensor_parallel_size=self.gpus,
            trust_remote_code=True,
            dtype="bfloat16",
        )
        self.tokenizer = AutoTokenizer.from_pretrained(self.name_or_path, trust_remote_code=True)

    def get_query(self, task):
        query = self.prompt.replace('{autoformalization_result}', task)
        message = [
                {"role": "system", "content": "You are an expert on Lean 4 and Isabelle."},
                {"role": "user", "content": query}
            ]
        return self.tokenizer.apply_chat_template(message, tokenize=False, add_generation_prompt=True)
    
        
    def generate_batch(self, task_list):
        queries = [self.get_query(task) for task in task_list]
        responses = self.model.generate(queries, sampling_params=SamplingParams(**self.sampling_params))
        new_data = []
        for response in responses:
            if response.outputs:
                new_data.append(response.outputs[0].text)
                mathes = re.findall(self.codeblock_pattern, response.outputs[0].text)
                response.outputs[0].text = "Generation failed"
                if mathes:
                    if any(token in mathes[0].strip() for token in self.banned_tokens):
                        continue
                    for l, line in enumerate(mathes[0].strip().split("\n")):
                        if any(tactic in line for tactic in self.allowed_tactics):
                            response.outputs[0].text = mathes[0].strip()
                            break
        return [[o.text for o in response.outputs] for response in responses]
    