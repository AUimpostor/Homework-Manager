# SPDX-FileCopyrightText: 2026 AUimpostor <auimpostor@outlook.com>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Copyright (C) 2026 AUimpostor <auimpostor@outlook.com>
# Homework Manager is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Homework Manager is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Homework Manager. If not, see <https://www.gnu.org/licenses/>.

"""只对 JSON 标量开放有限的表达式，不执行 Python 代码"""

import ast
import math
import operator

FUNCTIONS = {"int": int, "float": float, "str": str, "round": round, "min": min, "max": max,
             "startswith": str.startswith}
BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
          ast.Div: operator.truediv, ast.Eq: operator.eq, ast.NotEq: operator.ne,
          ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}
UNARY = {ast.Not: operator.not_, ast.USub: operator.neg, ast.UAdd: operator.pos}


def scalar(value):
    if (type(value) not in (int, bool, float, str, type(None))
            or isinstance(value, str) and len(value) > 4096
            or isinstance(value, int) and value.bit_length() > 256
            or isinstance(value, float) and not math.isfinite(value)):
        raise ValueError("迁移表达式的值超出范围")
    return value


def expression(source):
    if not isinstance(source, str) or len(source) > 512:
        raise ValueError("无效的迁移表达式")
    tree = ast.parse(source, mode="eval")
    if len(list(ast.walk(tree))) > 96:
        raise ValueError("迁移表达式过于复杂")

    def compile_node(node):
        if isinstance(node, ast.Constant):
            constant = scalar(node.value)
            return lambda value: constant
        if isinstance(node, ast.Name) and node.id == "value":
            return scalar
        if isinstance(node, ast.IfExp):
            test, yes, no = map(compile_node, (node.test, node.body, node.orelse))
            return lambda value: yes(value) if test(value) else no(value)
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
            terms = list(map(compile_node, node.values))
            return lambda value: all(term(value) for term in terms)
        if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY:
            operand = compile_node(node.operand)
            return lambda value: scalar(UNARY[type(node.op)](operand(value)))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            if node.func.id in FUNCTIONS:
                function = FUNCTIONS[node.func.id]
                args = list(map(compile_node, node.args))
                return lambda value: scalar(function(*(arg(value) for arg in args)))
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            op, right = type(node.ops[0]), node.comparators[0]
        elif isinstance(node, ast.BinOp):
            op, right = type(node.op), node.right
        else:
            raise ValueError("不支持的迁移表达式")
        if op not in BINARY:
            raise ValueError("不支持的迁移运算")
        left, right = compile_node(node.left), compile_node(right)

        def calculate(value):
            a, b = left(value), right(value)
            if op is ast.Mult and (isinstance(a, str) or isinstance(b, str)):
                raise ValueError("不允许重复字符串")
            return scalar(BINARY[op](a, b))
        return calculate

    return compile_node(tree.body)
