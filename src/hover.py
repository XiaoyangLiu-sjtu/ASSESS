import sys
import time
import json
import queue
import threading
import subprocess
from tqdm import tqdm
import concurrent.futures
from typing import Any, Dict, List, Optional


class HoverExtractor:
    """
    Given Lean code, extract hover information using a persistent Lean's LSP server.
    This class is designed to be used as a context manager for efficiency.
    """

    class IdGenerator:
        """Simple sequential ID generator for LSP requests."""
        def __init__(self):
            self.current_id = 1
        def next(self) -> int:
            used_id = self.current_id
            self.current_id += 1
            return used_id

    def __init__(self, lean_bin: str, virtual_uri: str, mathlib_path: str):
        self.lean_bin = lean_bin
        self.uri = virtual_uri
        self.mathlib_path = mathlib_path
        self.language_id = "lean4"
        self.preamble = "import Mathlib\n"
        self.doc_version = 1
        self.proc: Optional[subprocess.Popen] = None
        self.idgen = self.IdGenerator()
        self.response_dict: Dict[int, Any] = {}
        self.lock = threading.Lock()
        self.stdout_thread: Optional[threading.Thread] = None
        self.stderr_thread: Optional[threading.Thread] = None
        self.running = False
        self.diagnostics_event = threading.Event()  

    def __enter__(self):
        """Starts the server and initializes it with the preamble."""
        self._start_server()
        self._initialize_session()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Stops the server."""
        self._stop_server()

    def make_lsp_message(self, json_obj: Dict[str, Any]) -> bytes:
        """Formats a JSON object into an LSP message."""
        content = json.dumps(json_obj)
        return f"Content-Length: {len(content)}\r\n\r\n{content}".encode("utf-8")

    def _start_server(self):
        """Launches the Lean server as a subprocess."""
        try:
            self.proc = subprocess.Popen(
                [self.lean_bin, "--server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.mathlib_path
            )
        except FileNotFoundError:
            print("Failed to start Lean. Please ensure the 'lean' command is in your PATH.")
            sys.exit(1)
        except Exception as e:
            print(f"Error starting Lean: {e}")
            sys.exit(1)
        
        self.running = True
        self.stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self.stdout_thread.start()
        self.stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self.stderr_thread.start()

    def _stop_server(self):
        """Sends shutdown notifications and terminates the Lean server process."""
        self.running = False
        if self.proc:
            try:
                shutdown_req = {"jsonrpc": "2.0", "id": self.idgen.next(), "method": "shutdown"}
                self.proc.stdin.write(self.make_lsp_message(shutdown_req))
                self.proc.stdin.flush()
                time.sleep(0.1)
                exit_notify = {"jsonrpc": "2.0", "method": "exit"}
                self.proc.stdin.write(self.make_lsp_message(exit_notify))
                self.proc.stdin.flush()
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except (IOError, BrokenPipeError, ValueError):
                pass
            finally:
                self.proc = None
        
        if self.stdout_thread:
            self.stdout_thread.join(timeout=1)
        if self.stderr_thread:
            self.stderr_thread.join(timeout=1)

    def _read_stdout(self):
        """Reads and parses LSP messages from stdout."""
        try:
            while self.running and self.proc and self.proc.stdout:
                line = self.proc.stdout.readline()
                if not line: return

                if line.lower().startswith(b"content-length:"):
                    content_length = int(line.split(b":")[1].strip())
                    self.proc.stdout.readline()
                    body = self.proc.stdout.read(content_length)
                    try:
                        parsed = json.loads(body.decode("utf-8"))
                        if "id" in parsed:
                            with self.lock:
                                self.response_dict[parsed["id"]] = parsed
                        elif parsed.get("method") == "textDocument/publishDiagnostics":
                            self.diagnostics_event.set()
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
        except (IOError, ValueError):
            pass

    def _read_stderr(self):
        """Reads the stderr stream to prevent the process buffer from filling up."""
        try:
            while self.running and self.proc and self.proc.stderr:
                if not self.proc.stderr.readline():
                    break
        except (IOError, ValueError):
            pass

    def _lsp_request_and_wait(self, request: Dict[str, Any], timeout: float = 3.0) -> Optional[Dict[str, Any]]:
        """Sends an LSP request and waits for a response."""
        req_id = request["id"]
        with self.lock:
            self.response_dict.pop(req_id, None)

        if not (self.proc and self.proc.stdin):
            return None

        try:
            self.proc.stdin.write(self.make_lsp_message(request))
            self.proc.stdin.flush()
        except (IOError, BrokenPipeError):
            return None 

        start_time = time.monotonic()
        while time.monotonic() - start_time < timeout:
            with self.lock:
                if req_id in self.response_dict:
                    return self.response_dict.pop(req_id)
            time.sleep(0.01)
        return None

    def _initialize_session(self):
        """Sends the initial LSP handshake and opens the virtual document."""
        initialize_req = {
            "jsonrpc": "2.0", "id": self.idgen.next(), "method": "initialize",
            "params": {"processId": None, "rootUri": None, "capabilities": {}}
        }
        self._lsp_request_and_wait(initialize_req)

        initialized_notify = {"jsonrpc": "2.0", "method": "initialized", "params": {}}
        self.proc.stdin.write(self.make_lsp_message(initialized_notify))
        self.proc.stdin.flush()

        didopen_req = {
            "jsonrpc": "2.0", "method": "textDocument/didOpen",
            "params": {
                "textDocument": {"uri": self.uri, "languageId": self.language_id, "version": self.doc_version, "text": self.preamble}
            }
        }
        
        self.diagnostics_event.clear()
        self.proc.stdin.write(self.make_lsp_message(didopen_req))
        self.proc.stdin.flush()

        ready = self.diagnostics_event.wait(timeout=45.0) # Timeout for Mathlib
        if not ready:
            print("Warning: Timed out waiting for initial diagnostics. Server might be slow or failing.")

    def extract(self, code_snippet: str, out_path: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Extracts hover info for a new code snippet by updating the server's state.
        If out_path is provided, results are written to a file.
        The results are always returned as a list of dictionaries.
        """
        full_code = self.preamble + code_snippet
        self.doc_version += 1

        didchange_req = {
            "jsonrpc": "2.0", "method": "textDocument/didChange",
            "params": {
                "textDocument": {"uri": self.uri, "version": self.doc_version},
                "contentChanges": [{"text": full_code}]
            }
        }
        
        self.diagnostics_event.clear()
        if not (self.proc and self.proc.stdin and not self.proc.stdin.closed):
            raise ConnectionError("Lean server process is not running or stdin is closed.")
        
        self.proc.stdin.write(self.make_lsp_message(didchange_req))
        self.proc.stdin.flush()

        ready = self.diagnostics_event.wait(timeout=45.0)
        if not ready:  # Timed out waiting for extraction
            tqdm.write(f"Warning: Timed out waiting for diagnostics on snippet: {code_snippet[:60]}...")

        extract_results = []
        preamble_lines = self.preamble.count("\n")

        for line_idx_offset, line in enumerate(code_snippet.splitlines()):
            line_idx_actual = line_idx_offset + preamble_lines
            for char_idx, char in enumerate(line):
                hover_req = {
                    "jsonrpc": "2.0", "id": self.idgen.next(), "method": "textDocument/hover",
                    "params": {
                        "textDocument": {"uri": self.uri},
                        "position": {"line": line_idx_actual, "character": char_idx}
                    }
                }
                resp = self._lsp_request_and_wait(hover_req)

                new_entry = {"character": char, "row": line_idx_actual, "column": char_idx+1}
                if resp and "result" in resp and resp["result"]:
                    new_entry.update(resp["result"])
                extract_results.append(new_entry)

        if out_path:
            with open(out_path, "w", encoding="utf-8") as out_f:
                for item in extract_results:
                    out_f.write(json.dumps(item, ensure_ascii=False) + "\n")
        return extract_results


class ExtractorPool:
    """
    Manages a pool of persistent, pre-initialized HoverExtractor instances to avoid the costly Mathlib initialization for each task.
    This class is designed to be used as a context manager.
    """
    def __init__(self, num_workers: int, lean_bin: str, mathlib_path: str):
        self.num_workers = num_workers
        self.lean_bin = lean_bin
        self.mathlib_path = mathlib_path
        self.extractor_queue: queue.Queue[HoverExtractor] = queue.Queue(maxsize=num_workers)
        self._extractors: List[HoverExtractor] = []

    def __enter__(self):
        """Initializes all HoverExtractor instances and waits for them to be ready."""
        print(f"Initializing a pool of {self.num_workers} Lean servers... This may take a few minutes.")
        def _initialize_one(worker_id):
            try:
                uri = f"file:///virtual/pool_worker_{worker_id}.lean"
                extractor = HoverExtractor(lean_bin=self.lean_bin, virtual_uri=uri, mathlib_path=self.mathlib_path)
                extractor.__enter__() 
                return extractor
            except Exception as e:
                print(f"[Pool Initializer] Error creating worker {worker_id}: {e}")
                return None

        with concurrent.futures.ThreadPoolExecutor(max_workers=self.num_workers) as executor:
            initialized_extractors = list(executor.map(_initialize_one, range(self.num_workers)))
        for extractor in initialized_extractors:
            if extractor:
                self._extractors.append(extractor)
                self.extractor_queue.put(extractor)
        if not self._extractors:
            raise RuntimeError("Failed to initialize any Lean server instances in the pool.")
        
        print(f"Pool of {len(self._extractors)} extractors is ready.")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Shuts down all HoverExtractor instances in the pool."""
        print("Shutting down the extractor pool...")
        for extractor in self._extractors:
            extractor.__exit__(None, None, None)
        print("Pool shutdown complete.")

    def _worker_task(self, code_snippet: str, out_path: Optional[str]) -> List[Dict[str, Any]]:
        """The task for a single thread: get an extractor, use it, and return the data."""
        extractor = None
        try:
            extractor = self.extractor_queue.get(block=True, timeout=60)
            # The `extract` method handles both returning data and optionally writing to a file.
            results_data = extractor.extract(code_snippet, out_path)
            return results_data
        except queue.Empty:
            tqdm.write(f"Error: Timed out waiting for an available extractor.")
            raise
        except Exception as e:
            # This exception will be caught by the future in process_all
            tqdm.write(f"CRITICAL ERROR during task execution: {e}")
            raise
        finally:
            if extractor:
                self.extractor_queue.put(extractor)
    
    def process_all(self, code_snippets: List[str], out_paths: Optional[List[str]] = None) -> List[Optional[List[Dict[str, Any]]]]:
        """Processes all snippets in parallel using the managed pool."""
        if out_paths and len(code_snippets) != len(out_paths):
            raise ValueError("If provided, the number of code snippets must match the number of output paths.")

        # If out_paths is None, create a list of Nones to pass to the worker
        paths_to_process = out_paths if out_paths else [None] * len(code_snippets)
        
        # This list will hold the final results in the correct order
        final_results: List[Optional[List[Dict[str, Any]]]] = [None] * len(code_snippets)
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.num_workers) as executor:
            # Create a dictionary mapping each future to its original index
            future_to_index = {
                executor.submit(self._worker_task, snippet, path): i
                for i, (snippet, path) in enumerate(zip(code_snippets, paths_to_process))
            }

            # Use tqdm with as_completed for a responsive progress bar
            progress_iterator = tqdm(
                concurrent.futures.as_completed(future_to_index),
                total=len(code_snippets),
                desc="OPT Construction",
            )

            for future in progress_iterator:
                original_index = future_to_index[future]
                try:
                    # Place the result in the correct position in the final list
                    final_results[original_index] = future.result()
                except Exception as e:
                    # If a task failed, its spot in the results list will remain None
                    # The error is logged in _worker_task
                    pass
        
        return final_results
    

class HoverProcessor():
    """
    Process the hover information further.
    """

    def process_range_contents(self, extract_results):
        """
        Process the extracted results to map characters to their range and contents.
        """
        char_map = {}
        for item in extract_results:
            if len(item) == 3:  # No hover information
                continue
            char, range, contents = item.get("character"), item.get("range"), item.get("contents")
            k = (
                range["start"]["line"], range["start"]["character"],
                range["end"]["line"], range["end"]["character"]
            )
            # Store both the character and its contents
            char_map.setdefault(k, {"chars": [], "contents": contents})
            char_map[k]["chars"].append(char)

        process_results = [
            json.dumps(
                {
                    "".join(char_map[k]["chars"]): [[k[0], k[1]], [k[2], k[3]]],
                    "contents": char_map[k]["contents"]
                },
                ensure_ascii=False
            )
            for k in sorted(char_map)
        ]
        return process_results

    def get_theorem_name_element(self, process_results):
        """
        Find the theorem name element.
        """
        last_element = json.loads(process_results[-1])
        _, value = next(iter(last_element.items()))
        theorem_name_line = value[0][0]

        candidates_element = []
        for item_str in process_results:
            item = json.loads(item_str)
            _, value = next(iter(item.items()))
            start_line, start_char = value[0][0], value[0][1]
            if start_line == theorem_name_line:
                candidates_element.append((start_char, item))
        return min(candidates_element, key=lambda x: x[0])[1]
    
    def remove_header(self, lst, key):
        """
        remove the header from the hover information
        """
        for i, s in enumerate(lst):
            if key in s:
                return lst[i+1:-2]

    def character_concatenation(self, process_results_name):
        """
        if key is whitespace, concatenate with last_key
        """
        concatenated_results, last_key, last_hover_information = [], None, None
        for result in process_results_name:
            data = json.loads(result)
            key = next(iter(data))
            value = data[key]
            hover_information = data["contents"]["value"]

            if key.isspace():
                if last_key is not None:
                    key = last_key + key
                    hover_information = last_hover_information + hover_information
                    del concatenated_results[-1]
            else:
                last_key = key
                last_hover_information = hover_information

            concatenated_result = {key: value, "hover_information": hover_information}
            concatenated_results.append(json.dumps(concatenated_result, ensure_ascii=False))
        return concatenated_results
    
    def process(self, extract_results, out_path=None):
        process_results_range = self.process_range_contents(extract_results)
        if process_results_range == []:
            return []
        theorem_name_element = self.get_theorem_name_element(process_results_range)
        process_results_name = self.remove_header(process_results_range, next(iter(theorem_name_element)))
        concatenated_results = self.character_concatenation(process_results_name)
        
        modified_results = []
        for result in concatenated_results:
            data = json.loads(result)
            key = next(iter(data))
            value = data[key]  
            hover_information = data["hover_information"]
            key = key.replace("(", "").replace(")", "")  # Special handling for parentheses
            if key != "":
                modified_result = {key: value, "hover_information": hover_information}
                modified_results.append(json.dumps(modified_result, ensure_ascii=False))

        if out_path:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write("\n".join(modified_results) + "\n")
        return modified_results
    