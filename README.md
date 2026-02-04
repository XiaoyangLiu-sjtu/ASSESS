# [ICLR 2026] ASSESS

📝Official implementation for the paper:

ASSESS: A Semantic and Structural Evaluation Framework for Statement Similarity


<!-- ## 📁 Project Structure

建树时，要求
1. 必须以:= by sorry结尾
3. 只针对单个theorem建树，对于前置的一些def、lemma和theorem需要放在header中，否则会建树失败

只对通过编译的条目进行判断，自己用做评估指标使用的时候，数据格式与benchmark保持一致，但可精简为下方
```
[
    {
        "header": "import Mathlib\nimport Aesop\n\nset_option maxHeartbeats 0\n\nopen BigOperators Real Nat Topology Rat\n\n",
        "FL (Label)": "theorem numbertheory_4x3m7y3neq2003 (x y : ℤ) : 4 * x ^ 3 - 7 * y ^ 3 ≠ 2003 := by sorry",
        "sub_questions": [
            {
                "header": "import Mathlib.Tactic\n",
                "FL (Prediction)": "theorem my_favorite_theorem : ∀ x y : ℤ, 4 * x^3 - 7 * y^3 ≠ 2003  := by sorry",
            }
        ]
    }
    ...
]
``` -->