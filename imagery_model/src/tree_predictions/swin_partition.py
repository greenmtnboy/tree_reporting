"""Cut a ranked 512px Swin-S ONNX graph at each attention core."""

import math

import onnx
from onnx import helper, numpy_helper


def split(source, root, batch, *, mlp=False, grid_attention=False, blocks=False):
    root.mkdir(parents=True, exist_ok=True)
    if blocks and not (grid_attention and mlp):
        raise ValueError("Native stages require grid attention and fused MLP")
    if grid_attention:
        (root / "grid").touch()
    model = onnx.load(source)
    if [v.name for v in model.graph.input] != ["image"]:
        raise ValueError("Unexpected Swin graph input")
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
    inputs = {"image": [batch, 4, 512, 512]}
    idx = 0
    for stage, count in enumerate([2, 2, 18, 2]):
        level = 2 * stage + 1
        side, heads = 128 >> stage, 3 << stage
        width = heads * 32
        grid = (side + 6) // 7
        rows = batch * grid**2
        for j in range(count):
            pref = f"/encoder/features.{level}/features.{level}.{j}/"
            x = nodes[pref + "norm1/LayerNormalization"].input[0]
            # The shader implements Swin V1, alternating unshifted and shifted
            # blocks. Reject graph layouts with a different masking pattern.
            if (pref + "attn/Add_11" in nodes) != bool(j % 2):
                raise ValueError(f"Unexpected Swin shift in {pref}")
            qkv = nodes[pref + "attn/Add"].output[0]
            y = nodes[pref + "attn/MatMul_3"].input[0]
            bias = numpy_helper.to_array(weights[nodes[pref + "attn/Add_1"].input[1]])
            if bias.shape != (1, heads, 49, 49):
                raise ValueError("Expected Swin-S 7x7 attention")
            shape = [batch, side, side, width]
            spatial = [batch, side, side] if grid_attention else [rows, 49]
            with (root / f"{idx}.bin").open("wb") as stream:
                bias.tofile(stream)
                if grid_attention:
                    padding = use_grid_attention(nodes, weights, pref, width, shifted=j % 2)
                    padding.tofile(stream)
            outputs = [tensor(x, shape), tensor(qkv, [*spatial, 3 * width])]
            if j == 0:
                if stage == 0:
                    name = "/encoder/detail/detail.2/Relu_output_0"
                    skip[name] = [batch, 64, 256, 256]
                else:
                    suffix = f"_{stage - 1}" if stage > 1 else ""
                    name = nodes[f"/encoder/Transpose{suffix}"].input[0]
                    skip[name] = [batch, side * 2, side * 2, width // 2]
                outputs.append(tensor(name, skip[name]))
            if blocks:
                # Only the input stem and the three downsamplers stay in ONNX.
                # The last partition receives detail plus the four stage outputs.
                if j == 0:
                    if stage and name not in inputs:
                        raise ValueError(f"Unexpected Swin feature pyramid input in {pref}")
                    boundary = [tensor(x, shape)]
                    if not stage:
                        boundary.append(tensor(name, skip[name]))
                    part(f"stage{stage}", inputs, boundary)
                elif x not in inputs:
                    raise ValueError(f"Unexpected block input in {pref}")
                save_block(root / f"block{idx}.bin", nodes, weights, pref, width, shifted=j % 2)
                save_mlp(root / f"mlp{idx}.bin", nodes, weights, pref, width)
                inputs = {nodes[pref + "Add_1"].output[0]: shape}
                idx += 1
                continue
            # ONNX Runtime may return a graph input directly for an identity
            # output. The runner retains that buffer across the boundary.
            if mlp:
                outputs = [v for v in outputs if v.name not in inputs]
            part(idx, inputs, outputs)
            inputs = {x: shape, y: [*spatial, width]}
            if mlp:
                residual = nodes[pref + "Add"].output[0]
                norm = nodes[pref + "norm2/LayerNormalization"].output[0]
                part(f"mlp{idx}", inputs, [tensor(residual, shape), tensor(norm, shape)])
                save_mlp(root / f"mlp{idx}.bin", nodes, weights, pref, width)
                inputs = {nodes[pref + "Add_1"].output[0]: shape}
            idx += 1
    part(idx, {**inputs, **skip}, list(model.graph.output))
    return list(model.graph.output)


def save_mlp(path, nodes, weights, pref, width):
    """Pack both projections in shader order, each followed by its bias."""
    # Only replace the exact erf-based GELU from the v7 export. A model
    # using a different nonlinearity must keep its ONNX implementation.
    base = pref + "mlp/mlp.1/"

    def check(name, op, *args):
        node = nodes[base + name]
        if node.op_type != op or list(node.input) != list(args):
            raise ValueError(f"Unexpected MLP activation in {pref}")
        return node.output[0]

    def scalar(suffix, value):
        name = "Constant" + suffix
        result = check(name, "Constant")
        scalar = numpy_helper.to_array(nodes[base + name].attribute[0].t)
        if scalar.shape != () or not math.isclose(float(scalar), value, abs_tol=1e-7):
            raise ValueError(f"Unexpected GELU coefficient in {pref}")
        return result

    x = nodes[pref + "mlp/mlp.0/Add"].output[0]
    scaled = check("Div", "Div", x, scalar("", 2**0.5))
    erf = check("Erf", "Erf", scaled)
    plus = check("Add", "Add", erf, scalar("_1", 1))
    product = check("Mul", "Mul", x, plus)
    activated = check("Mul_1", "Mul", product, scalar("_2", 0.5))
    expected_input = nodes[pref + "norm2/LayerNormalization"].output[0]

    with path.open("wb") as stream:
        for layer, k, n in ((0, width, 4 * width), (3, 4 * width, width)):
            base = pref + f"mlp/mlp.{layer}/"
            mul, add = nodes[base + "MatMul"], nodes[base + "Add"]
            if (
                mul.op_type != "MatMul"
                or mul.input[0] != expected_input
                or add.op_type != "Add"
                or add.input[1] != mul.output[0]
            ):
                raise ValueError(f"Unexpected MLP projection in {base}")
            expected_input = activated
            matrix = weights[mul.input[1]]
            bias = weights[add.input[0]]
            for tensor, shape in ((matrix, [k, n]), (bias, [n])):
                if tensor.data_type != onnx.TensorProto.FLOAT or list(tensor.dims) != shape:
                    raise ValueError(f"Unexpected MLP weights in {base}")
                numpy_helper.to_array(tensor).tofile(stream)
    residual = nodes[pref + "Add_1"]
    if residual.op_type != "Add" or list(residual.input) != [
        nodes[pref + "Add"].output[0],
        nodes[pref + "mlp/mlp.3/Add"].output[0],
    ]:
        raise ValueError(f"Unexpected MLP residual in {pref}")


def use_grid_attention(nodes, weights, pref, width, *, shifted):
    """Bypass window packing, shifting and cropping on each side of attention."""
    qkv = nodes[pref + "attn/MatMul"]
    qkv_add = nodes[pref + "attn/Add"]
    proj = nodes[pref + "attn/MatMul_3"]
    proj_add = nodes[pref + ("attn/Add_12" if shifted else "attn/Add_2")]
    skip = nodes[pref + "Add"]
    for mul, add in ((qkv, qkv_add), (proj, proj_add)):
        if mul.op_type != "MatMul" or add.op_type != "Add" or add.input[1] != mul.output[0]:
            raise ValueError(f"Unexpected attention projection in {pref}")
    # Zero tokens projected through the learned affine transform contribute
    # the key and value biases. Padded query outputs are cropped away.
    bias = weights[qkv_add.input[0]]
    if bias.data_type != onnx.TensorProto.FLOAT or list(bias.dims) != [3 * width]:
        raise ValueError(f"Unexpected QKV bias in {pref}")
    norm = nodes[pref + "norm1/LayerNormalization"]
    pad = nodes[pref + "attn/Pad"]
    mode = next((a.s for a in pad.attribute if a.name == "mode"), b"constant")
    if (
        pad.op_type != "Pad"
        or mode != b"constant"
        or pad.input[0] != norm.output[0]
        or any(pad.input[2:])
    ):
        raise ValueError(f"Expected zero padding in {pref}")
    if skip.op_type != "Add" or skip.input[0] != norm.input[0]:
        raise ValueError(f"Unexpected attention residual in {pref}")
    qkv.input[0] = norm.output[0]
    skip.input[1] = proj_add.output[0]
    return numpy_helper.to_array(bias)[width:]


def save_block(path, nodes, weights, pref, width, *, shifted):
    """Write norm1, QKV, output projection and norm2 in GPU binding order."""
    with path.open("wb") as stream:

        def write(name, shape):
            value = weights[name]
            if value.data_type != onnx.TensorProto.FLOAT or list(value.dims) != shape:
                raise ValueError(f"Unexpected parameter {name} in {pref}")
            numpy_helper.to_array(value).tofile(stream)

        def norm(which):
            node = nodes[pref + which + "/LayerNormalization"]
            attrs = {a.name: helper.get_attribute_value(a) for a in node.attribute}
            if (
                node.op_type != "LayerNormalization"
                or len(node.input) != 3
                or attrs.get("axis", -1) != -1
                or attrs.get("stash_type", 1) != onnx.TensorProto.FLOAT
                or (which == "norm2" and node.input[0] != nodes[pref + "Add"].output[0])
                or not math.isclose(attrs.get("epsilon", 1e-5), 1e-5, rel_tol=1e-6)
            ):
                raise ValueError(f"Unexpected layer normalization in {pref}")
            write(node.input[1], [width])
            write(node.input[2], [width])

        norm("norm1")
        write(nodes[pref + "attn/MatMul"].input[1], [width, 3 * width])
        write(nodes[pref + "attn/Add"].input[0], [3 * width])
        write(nodes[pref + "attn/MatMul_3"].input[1], [width, width])
        write(nodes[pref + ("attn/Add_12" if shifted else "attn/Add_2")].input[0], [width])
        norm("norm2")
