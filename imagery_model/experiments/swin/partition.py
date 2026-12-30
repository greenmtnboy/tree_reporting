"""Cut a ranked 512px Swin-S ONNX graph at each attention core."""

import sys
from pathlib import Path

import onnx
from onnx import helper, numpy_helper


def split(source, root):
    root.mkdir(parents=True, exist_ok=True)
    model = onnx.load(source)
    nodes = {n.name: n for n in model.graph.node}
    weights = {x.name: x for x in model.graph.initializer}

    def part(index, inputs, outputs):
        used = {v.name for v in outputs}
        live = []
        for node in reversed(model.graph.node):
            if used.intersection(node.output).difference(inputs):
                live.append(node)
                used.update(node.input)
        for name in inputs:
            if name not in used:
                raise ValueError(f"Unused input {name} in part {index}")
        graph = helper.make_graph(
            live[::-1],
            f"part{index}",
            [tensor(k, shape) for k, shape in inputs.items()],
            outputs,
            [v for k, v in weights.items() if k in used],
        )
        sub = helper.make_model(
            graph, opset_imports=model.opset_import, ir_version=model.ir_version
        )
        onnx.checker.check_model(sub)
        onnx.save(sub, root / f"{index}.onnx")

    def tensor(name, shape):
        return helper.make_tensor_value_info(name, onnx.TensorProto.FLOAT, shape)

    # Save the high-resolution detail layer plus the first three stage outputs.
    # The last partition consumes them to build the feature pyramid.
    skip = {}
    inputs = {"image": [8, 4, 512, 512]}
    idx = 0
    for stage, count in enumerate([2, 2, 18, 2]):
        level = 2 * stage + 1
        side, heads = 128 >> stage, 3 << stage
        width = heads * 32
        grid = (side + 6) // 7
        rows = 8 * grid**2
        for j in range(count):
            pref = f"/encoder/features.{level}/features.{level}.{j}/"
            x = nodes[pref + "norm1/LayerNormalization"].input[0]
            qkv = nodes[pref + "attn/Add"].output[0]
            y = nodes[pref + "attn/MatMul_3"].input[0]
            bias = numpy_helper.to_array(weights[nodes[pref + "attn/Add_1"].input[1]])
            if bias.shape != (1, heads, 49, 49):
                raise ValueError("Expected Swin-S 7x7 attention")
            bias.tofile(root / f"{idx}.bin")
            shape = [8, side, side, width]
            outputs = [tensor(x, shape), tensor(qkv, [rows, 49, 3 * width])]
            if j == 0:
                if stage == 0:
                    name = "/encoder/detail/detail.2/Relu_output_0"
                    skip[name] = [8, 64, 256, 256]
                else:
                    suffix = f"_{stage - 1}" if stage > 1 else ""
                    name = nodes[f"/encoder/Transpose{suffix}"].input[0]
                    skip[name] = [8, side * 2, side * 2, width // 2]
                outputs.append(tensor(name, skip[name]))
            part(idx, inputs, outputs)
            inputs = {x: shape, y: [rows, 49, width]}
            idx += 1
    part(idx, {**inputs, **skip}, list(model.graph.output))


if __name__ == "__main__":
    split(Path(sys.argv[1]), Path(sys.argv[2]))
