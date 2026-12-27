#!/usr/bin/env python

# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#     Gabes Jean, naparuba@gmail.com
#     Gerhard Lausser, Gerhard.Lausser@consol.de
#     Gregory Starck, g.starck@gmail.com
#     Hartmut Goebel, h.goebel@goebel-consult.de
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Shinken is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Shinken.  If not, see <http://www.gnu.org/licenses/>.

import re

from shinken.util import strip_and_uniq


"""
Here is a node class for complex_expression(s) and a factory to create them
"""

class ComplexExpressionNode(object):
    def __init__(self):
        self.operand = None
        self.sons = []
        self.configuration_errors = []
        self.not_value = False
        self.leaf = False
        self.content = None

    def __str__(self):
        if not self.leaf:
            return "Op:'%s' Leaf:%s Sons:'[%s] IsNot:%s'" % \
                   (self.operand, self.leaf, ','.join([str(s) for s in self.sons]), self.not_value)
        return 'IS LEAF %s' % self.content

    def resolve_elements(self):
        if self.leaf:
            if not self.content:
                return set()
            return set(self.content)

        not_nodes = [s for s in self.sons if s.not_value]
        positiv_nodes = [s for s in self.sons if not s.not_value]
        if not self.operand:
            self.operand = '|'

        res = set()
        i = 0
        for n in positiv_nodes:
            node_members = n.resolve_elements()
            if self.operand == '|':
                res = res.union(node_members)
            elif self.operand == '&':
                if i == 0:
                    res = node_members
                else:
                    res = res.intersection(node_members)
            i += 1

        for n in not_nodes:
            res = res.difference(n.resolve_elements())
        return res

    def is_valid(self):
        if self.leaf:
            return not self.configuration_errors
        valid = bool(self.sons) and not self.configuration_errors
        for son in self.sons:
            if not son.is_valid():
                self.configuration_errors.extend(
                    [e for e in son.configuration_errors if e not in self.configuration_errors])
                valid = False
        return valid


class ComplexExpressionFactory(object):
    def __init__(self, ctx='hostgroups', grps=None, all_elements=None):
        self.ctx = ctx
        self.grps = grps
        self.all_elements = all_elements

    # Parse an expression like "linux&(web|file)&!test,win":
    #   , |  hosts of one of the groups
    #   & +  hosts of all the groups, comes before the previous ones
    #   !    removes the hosts of the group or of the parentheses that follow
    # Always return a node: if the pattern is wrong, it has configuration_errors
    def eval_cor_pattern(self, pattern):
        tokens = [t.strip() for t in re.split(r'([()&+|,])', pattern)]
        tokens = [t for t in tokens if t]
        try:
            node = self._eval_union(tokens)
            if tokens:
                raise ValueError("a ')' without '('")
            # The host_name of a service template can be "!host", to remove it from its
            # hostgroup_name: this is not the name of a template, so it has no host.
            if node.not_value and (self.ctx == 'hostgroups' or node.resolve_elements()):
                raise ValueError("only hosts to remove: write '*&!...' for all the other ones")
        except ValueError as exp:
            node = ComplexExpressionNode()
            node.configuration_errors.append(
                "the %s expression '%s' has %s" % (self.ctx, pattern.strip(), exp))
        return node

    # The next functions consume the tokens they know at the start of the list
    def _eval_union(self, tokens):
        return self._eval_operation('|', (',', '|'), self._eval_intersection, tokens)

    def _eval_intersection(self, tokens):
        return self._eval_operation('&', ('&', '+'), self._eval_element, tokens)

    def _eval_operation(self, operand, operators, eval_son, tokens):
        sons = []
        while True:
            # A list can have a void element, like "linux,,win,"
            while tokens and tokens[0] in operators:
                tokens.pop(0)
            if tokens and tokens[0] != ')' and not (operand == '&' and tokens[0] in (',', '|')):
                sons.append(eval_son(tokens))
            if not tokens or tokens[0] not in operators:
                break
        if not sons:
            raise ValueError("an operator or parentheses without element")
        # "(linux)" or "(!linux)" are the same without the parentheses
        return sons[0] if len(sons) == 1 else self._get_operation(operand, sons)

    def _eval_element(self, tokens):
        token = tokens.pop(0)
        name = token.lstrip('! ')
        not_value = (token[:len(token) - len(name)].count('!') % 2 == 1)
        if token == '(' or (not name and tokens and tokens[0] == '('):
            if token != '(':
                tokens.pop(0)
            node = self._eval_union(tokens)
            if not tokens:
                raise ValueError("a '(' without ')'")
            tokens.pop(0)
        elif not name:
            raise ValueError("a '!' without element")
        else:
            node = ComplexExpressionNode()
            node.operand = self.ctx
            node.leaf = True
            obj, error = self.find_object(name)
            if error is None:
                node.content = obj
            else:
                node.configuration_errors.append(error)
        if tokens and tokens[0] not in ('&', '+', ',', '|', ')'):
            raise ValueError("no operator before '%s'" % tokens[0])
        # It can already be a NOT: !(!linux) is linux
        node.not_value = (node.not_value != not_value)
        return node

    def _get_operation(self, operand, sons):
        node = ComplexExpressionNode()
        node.operand = operand
        node.sons = sons
        # "!linux&!win" is "!(linux|win)". So a node always has something to remove
        # hosts from, or is itself removed from another one.
        if all(son.not_value for son in sons):
            node.operand = '|'
            node.not_value = True
            for son in sons:
                son.not_value = False
        return node

    def find_object(self, pattern):
        obj = None
        error = None
        pattern = pattern.strip()
        if pattern == '*':
            obj = [h.host_name for h in self.all_elements.items.values()
                   if getattr(h, 'host_name', '') != '' and not h.is_tpl()]
            return obj, error

        if self.ctx == 'hostgroups':
            hg = self.grps.find_by_name(pattern)
            if hg is None:
                return None, "the hostgroup '%s' is unknown" % pattern
            elts = strip_and_uniq(hg.get_hosts())
            if '*' in elts:
                elts.extend([h.host_name for h in self.all_elements.items.values()
                             if getattr(h, 'host_name', '') != '' and not h.is_tpl()])
                elts.remove('*')
            return elts, error

        obj = self.grps.find_hosts_that_use_template(pattern)
        return obj, error
