import json
import math
import uuid
import pathlib
from graphviz import Digraph
from apted import APTED, Config
import src.utilser as utilser


CHARS_FOR_BINDER = set("<SLOT>:{}()[]")
CHARS_FOR_TYPED_BINDER = set("<SLOT>:")


class OPTBuilder:
    class Node:
        def __init__(self, formal_content, range, hover_information):
            self.formal_content = formal_content
            self.range = range
            self.hover_information = hover_information
            self.children = []

        def to_dict(self):
            return {
                "formal_content": self.formal_content,
                "range": [[self.range[0], self.range[1]], [self.range[2], self.range[3]]] if self.range != (-1, -1, math.inf, math.inf) else [[-1, -1], [-1, -1]],
                "hover_information": self.hover_information,
                "children": [child.to_dict() for child in self.children]
            }

    def parse_jsonl_content(self, process_results):
        nodes = []
        for item in process_results:
            obj = json.loads(item)
            formal_content = next(iter(obj))
            range_content = obj[formal_content]  
            hover_information = obj["hover_information"]
            (sl, sc), (el, ec) = range_content
            nodes.append(self.Node(formal_content, (sl, sc, el, ec), hover_information))
        return nodes
    
    @staticmethod
    def get_range(a, b):
        sl1, sc1, el1, ec1 = a
        sl2, sc2, el2, ec2 = b
        starts_before = (sl1 < sl2) or (sl1 == sl2 and sc1 <= sc2)
        ends_after = (el1 > el2) or (el1 == el2 and ec1 >= ec2)
        return starts_before and ends_after and a != b

    def build_tree(self, nodes):
        root = self.Node("root_node", (-1, -1, math.inf, math.inf), "")
        nodes.sort(key=lambda n: (n.range[0], n.range[1], -n.range[2], -n.range[3]))
        for n in nodes:
            parent = root
            for cand in nodes:
                if cand is n:
                    continue
                if self.get_range(cand.range, n.range):
                    if parent is root or self.get_range(parent.range, cand.range):
                        parent = cand
            parent.children.append(n)
        return root
    
    def extract_tree(self, tree):
        tree_nodes = []
        def traverse(nodes):
            for node in nodes:
                parent_info = {node["formal_content"]: node["range"]}
                children_info = []
                for child in node.get("children", []):
                    if "formal_content" in child and "range" in child:
                        children_info.append({child["formal_content"]: child["range"]})
                if children_info:
                    tree_nodes.append([parent_info] + children_info)
                if node.get("children"):
                    traverse(node["children"])
        traverse(tree)
        return tree_nodes

    def generate_placeholder(self, source_text, parent_node, child_nodes):  # generate placeholders for the given parent nodes
        all_nodes = [parent_node] + child_nodes
        initial_coords = next(iter(all_nodes[0].values()))
        min_coord = initial_coords[0]
        max_coord = initial_coords[1]
      
        for node in all_nodes:
            coords = next(iter(node.values()))
            current_start, current_end = coords[0], coords[1]
            if current_start < min_coord:
                min_coord = current_start
            if current_end > max_coord:
                max_coord = current_end
        start_col = min_coord[1]
        end_col = max_coord[1]

        # Get the actual substring. This part remains the same.
        actual_substring = source_text[start_col:end_col]

        # Generate the new placeholder by preserving structure.
        placeholder_parts = []
        
        # Get the start and end indices of each child relative to the actual_substring
        child_spans = []
        for node in child_nodes:
            coords = next(iter(node.values()))
            start_index = coords[0][1] - start_col
            end_index = coords[1][1] - start_col
            child_spans.append((start_index, end_index))

        # Sort children by their start position to process them in order
        child_spans.sort()

        current_index = 0
        for start, end in child_spans:
            # Add the structural part (the gap) that comes before this child
            if start > current_index:
                placeholder_parts.append(actual_substring[current_index:start])
            
            # Add the placeholder for the child's content
            placeholder_parts.append("<SLOT>")

            # Move the cursor to the end of this child's span
            current_index = end

        # Add any trailing structural part after the very last child
        if current_index < len(actual_substring):
            placeholder_parts.append(actual_substring[current_index:])

        placeholder_substring = "".join(placeholder_parts)
        return (parent_node, placeholder_substring.replace("(", "").replace(")", ""))  # Special handling for parentheses

    def rewrite_placeholder(self, list_a, list_b):  # remove the extra placeholders for the given parent nodes
        lookup_map = {}

        def build_lookup_map(current_obj):
            if isinstance(current_obj, list):
                for item in current_obj:
                    build_lookup_map(item)
            elif isinstance(current_obj, dict):
                composite_key = (
                    current_obj["formal_content"],
                    tuple(map(tuple, current_obj["range"]))
                )
                lookup_map[composite_key] = current_obj
                for value in current_obj["children"]:
                    build_lookup_map(value)
        build_lookup_map(list_a)

        for match_dict, update_value in list_b:
            match_content = next(iter(match_dict.keys()))
            match_range = next(iter(match_dict.values()))
            composite_key = (
                match_content,
                tuple(map(tuple, match_range))
            )
            if composite_key in lookup_map:
                parent_to_update = lookup_map[composite_key]
                parent_to_update["formal_content"] = update_value
            else:
                print(f"Warning! {composite_key} not found in list_a")

        def remove_key_recursive(obj, key_to_remove):
            if isinstance(obj, list):
                for item in obj:
                    remove_key_recursive(item, key_to_remove)
            elif isinstance(obj, dict):
                for key in list(obj.keys()):
                    if key == key_to_remove:
                        del obj[key]
                    else:
                        remove_key_recursive(obj[key], key_to_remove)
        remove_key_recursive(list_a, "range")
        return list_a

    def _get_transformed_binder_content(self, child):
        if not isinstance(child, dict) or "formal_content" not in child:
            return None

        child_content = child.get("formal_content", "").strip()
        if not child_content:
            return None

        child_content_no_space = "".join(child_content.split())
        child_chars = set(child_content_no_space)        
        if child_chars.issubset(CHARS_FOR_TYPED_BINDER):
            return f"({child_content})"
        elif child_chars.issubset(CHARS_FOR_BINDER):
            return child_content#.replace("{", "(").replace("}", ")").replace("[", "(").replace("]", ")")
        return None

    def process_formal_structure(self, node):
        # 1. Recurse on children first (post-order traversal).
        if "children" in node and node["children"]:
            for child in node["children"]:
                self.process_formal_structure(child)
        formal_content = node.get("formal_content", "")
        
        # 2. Trigger the splicing logic for '∀' or 'fun' nodes.
        if "∀" in formal_content or "fun" in formal_content:
            new_children = []
            child_iterator = iter(node.get("children", []))
            
            # Deconstruct the string by its placeholders
            string_parts = formal_content.split("<SLOT>")
            # Reconstruct the string by filling the gaps sequentially
            final_string_parts = [string_parts[0]]
            
            # Iterate through the "gaps" where the placeholders used to be
            for i in range(len(string_parts)-1):
                try:
                    child = next(child_iterator)
                    transformed_content = self._get_transformed_binder_content(child)
                    if transformed_content is not None:
                        # Success: Splice this child's content into the string
                        final_string_parts.append(transformed_content)
                        # And promote its children
                        new_children.extend(child.get("children", []))
                    else:
                        # Failure: This child is not a splicable binder.
                        # Add a placeholder back to the string and keep the child.
                        final_string_parts.append("<SLOT>")
                        new_children.append(child)
                except StopIteration:
                    # Ran out of children, but more placeholders exist in the string.
                    final_string_parts.append("<SLOT>")
                
                # Add the static text that came after the placeholder
                final_string_parts.append(string_parts[i + 1])
                
            # Keep any remaining children that didn"t map to a placeholder
            new_children.extend(list(child_iterator))
            
            # 3. Update the node with the newly constructed string and child list
            node["formal_content"] = "".join(final_string_parts)
            node["children"] = new_children
        return [node]

    def build(self, process_results, out_path, informal_statement, header, formal_statement):
        # Extract nodes from the tree
        nodes = self.parse_jsonl_content(process_results)
        initial_tree_results = self.build_tree(nodes).to_dict()
        tree_nodes = self.extract_tree(initial_tree_results["children"])

        # Build placeholders for nodes
        modified_nodes = []
        for nodes in tree_nodes:
            modified_nodes.append(self.generate_placeholder(formal_statement, nodes[0], nodes[1:]))
        tree_results = self.rewrite_placeholder([initial_tree_results], modified_nodes)

        try:
            # post-process_1: delete the root node
            node = tree_results[0]["children"][0]
            # post-process_2: unify the position of : in "∀" and "fun"
            tree_results = self.process_formal_structure(node)  # Special handling for "∀" and "fun"
        except:
            tree_results = [{"formal_content": "error", "hover_information": "", "children": []}]

        tree_results.insert(0, {"informal_statement": informal_statement, "header": header, "formal_statement": formal_statement})
        utilser.write_json(out_path, tree_results) if out_path else None
        return tree_results[1]


class OPTVisualizer:    
    def __init__(self, node_shape="box", font_name="Helvetica", font_size="20"):
        self.node_shape = node_shape
        self.font_name = font_name
        self.font_size = font_size

    def _build_dot(self, node, g: Digraph, parent_id=None, fltree=True):
        nid = f"n{uuid.uuid4().hex}"
        content = node.get("formal_content", "") if fltree else node.get("informal_content", "")
        safe_content = content.replace('\\', '\\\\').replace('<', r'\<').replace('>', r'\>')
        safe_formal_content = safe_content.replace('"', r'\"')
        g.node(nid, safe_formal_content)
        if parent_id:
            g.edge(parent_id, nid)
        for ch in node.get("children", []):
            self._build_dot(ch, g, nid, fltree=fltree)

    def visualize(self, tree_results, out_path=None, out_format="png", fltree=True):
        g = Digraph("OPT", graph_attr={"rankdir": "TB"}, node_attr={"shape": self.node_shape, "fontname": self.font_name, "fontsize": self.font_size})
        self._build_dot(tree_results, g, fltree=fltree)
        if out_path:
            out_path = pathlib.Path(out_path)
            g.render(out_path.stem, out_path.parent, format=out_format, cleanup=True)


class OPTSimilarer:
    class Node:
        """Represents a single node in the tree."""
        __slots__ = ("formal_content", "children")

        def __init__(self, formal_content, children):
            self.formal_content = formal_content
            self.children = children or []

        def get_children(self):
            return self.children

    class _APConfig(Config):
        """Configuration for the Tree Edit Distance algorithm, defining operation costs."""
        def children(self, node):
            return node.children

        def insert(self, node):
            return 1

        def delete(self, node):
            return 1

        def rename(self, n1, n2):
            return 0 if n1.formal_content == n2.formal_content else 1

    @staticmethod
    def _load_json_opt(data):
        """Recursively builds a tree from a dictionary."""
        def build(d):
            return OPTSimilarer.Node(
                d["formal_content"],
                [build(c) for c in d.get("children", [])]
            )
        return build(data)

    @staticmethod
    def _tree_size(node):
        """Calculates the total number of nodes in a tree."""
        return 1 + sum(OPTSimilarer._tree_size(ch) for ch in node.children)

    @staticmethod
    def _subtree_code(node):
        """Generates a unique string representation for a subtree."""
        if not node.children:
            return node.formal_content
        children_codes = ",".join(OPTSimilarer._subtree_code(c) for c in node.children)
        return f"{node.formal_content}({children_codes})"

    @staticmethod
    def _collect_subtree_codes(node, multiset):
        """Recursively collects all subtree codes into a multiset."""
        code = OPTSimilarer._subtree_code(node)
        multiset[code] = multiset.get(code, 0) + 1
        for ch in node.children:
            OPTSimilarer._collect_subtree_codes(ch, multiset)

    def similarer(self, data_a=None, data_b=None, path_a=None, path_b=None):
        """
        Calculates similarity between two trees from data or file paths.

        Args:
            data_a: Dictionary representing the first tree.
            data_b: Dictionary representing the second tree.
            path_a: File path to the JSON for the first tree.
            path_b: File path to the JSON for the second tree.

        Returns:
            A dictionary containing tree sizes, TED, TED similarity, and Subtree Jaccard similarity.
        """
        if path_a and path_b:
            data_a, data_b = utilser.read_json(path_a), utilser.read_json(path_b)
        tree_a = self._load_json_opt(data_a)
        tree_b = self._load_json_opt(data_b)

        # 1. Tree Edit Distance (TED) Calculation
        ted = APTED(tree_a, tree_b, self._APConfig()).compute_edit_distance()
        size_a = self._tree_size(tree_a)
        size_b = self._tree_size(tree_b)
        ted_similarity = 1.0 - (ted / max(size_a, size_b)) if max(size_a, size_b) > 0 else 1.0

        # 2. Subtree Jaccard Similarity Calculation
        ca, cb = {}, {}
        self._collect_subtree_codes(tree_a, ca)
        self._collect_subtree_codes(tree_b, cb)
        inter = sum(min(ca[k], cb.get(k, 0)) for k in ca)
        union = sum(ca.values()) + sum(cb.values()) - inter
        jacc = inter / union if union else 1.0

        # 3. Return the result
        return {
            "size_a": size_a,
            "size_b": size_b,
            "ted": ted,
            "ted_similarity": ted_similarity,
            "subtree_jaccard": jacc,
        }
    